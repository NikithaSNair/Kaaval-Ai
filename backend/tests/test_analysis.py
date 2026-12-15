import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.models.database import Case, Entity, EntityMessage, EvidenceFile, Message
from app.services.analysis import add_entity_message_link, extract_case_entities
from app.services.extract.whatsapp import extract_whatsapp_file


class AnalysisEntityTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(self.engine)
        self.case_id = "analysis-test-case"

        with Session(self.engine) as session:
            session.add_all([
                Message(
                    case_id=self.case_id,
                    source="whatsapp",
                    sender="Asha",
                    content=(
                        "Contact me at asha@example.org. "
                        "My number is +91 98765 43210. "
                        "Profile: @asha_123 "
                        "Website: https://example.com"
                    ),
                ),
                Message(
                    case_id=self.case_id,
                    source="whatsapp",
                    sender="Rohan",
                    content="See you tomorrow, Asha.",
                ),
            ])
            session.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_extract_entities_and_repeat_without_duplicates(self):
        with Session(self.engine) as session:
            first_count = extract_case_entities(session, self.case_id)
            session.commit()

            first_entities = session.exec(
                select(Entity).where(Entity.case_id == self.case_id)
            ).all()

            self.assertEqual(first_count, 6)

            by_key = {
                (entity.entity_type, entity.normalized_value): entity
                for entity in first_entities
            }

            self.assertIn(("person", "asha"), by_key)
            self.assertIn(("person", "rohan"), by_key)
            self.assertIn(("email", "asha@example.org"), by_key)
            self.assertIn(("phone", "919876543210"), by_key)
            self.assertIn(("username", "@asha_123"), by_key)
            self.assertIn(("url", "https://example.com"), by_key)

            source_ids = {
                message.id
                for message in session.exec(
                    select(Message).where(Message.case_id == self.case_id)
                ).all()
            }

            for entity in first_entities:
                self.assertTrue(set(entity.source_message_ids).issubset(source_ids))

            second_count = extract_case_entities(session, self.case_id)
            session.commit()

            second_entities = session.exec(
                select(Entity).where(Entity.case_id == self.case_id)
            ).all()

            self.assertEqual(second_count, first_count)
            self.assertEqual(len(second_entities), len(first_entities))

            em_links = session.exec(
                select(EntityMessage).where(EntityMessage.case_id == self.case_id)
            ).all()
            expected_links = sum(len(ent.source_message_ids or []) for ent in second_entities)
            self.assertEqual(len(em_links), expected_links)
            self.assertGreater(len(em_links), 0)

    def test_entity_message_unique_and_cross_case_constraints(self) -> None:
        with Session(self.engine) as session:
            extract_case_entities(session, self.case_id)
            session.commit()

            em_existing = session.exec(
                select(EntityMessage).where(EntityMessage.case_id == self.case_id)
            ).first()
            self.assertIsNotNone(em_existing)
            ent_a = session.get(Entity, em_existing.entity_id)

            # Duplicate (entity_id, message_id) rejected by unique constraint
            dup = EntityMessage(
                case_id=self.case_id,
                entity_id=em_existing.entity_id,
                message_id=em_existing.message_id,
            )
            session.add(dup)
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            # Cross-case link prevented by add_entity_message_link
            other_case = Case(case_number="KAAVAL-2099-001", title="OTHER")
            session.add(other_case)
            session.flush()
            msg_b = Message(
                case_id=other_case.id,
                source="whatsapp",
                content="cross-case message",
            )
            session.add(msg_b)
            session.commit()
            session.refresh(msg_b)

            with self.assertRaises(ValueError):
                add_entity_message_link(session, entity=ent_a, message=msg_b)

    def test_reextraction_stale_cleanup_preserves_other_evidence_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            p1 = Path(tmp_dir) / "chat1.txt"
            p2 = Path(tmp_dir) / "chat2.txt"
            p1.write_text(
                "04/05/2026, 10:00 - Asha: Reach me at asha@example.org\n"
                "04/05/2026, 10:01 - Vanished: Only in file one vanish@example.org\n",
                encoding="utf-8",
            )
            p2.write_text(
                "04/05/2026, 11:00 - Asha: Also in file two asha@example.org\n",
                encoding="utf-8",
            )

            with Session(self.engine) as session:
                re_case = Case(case_number="KAAVAL-2099-002", title="REEXTRACT")
                session.add(re_case)
                session.flush()
                ev1 = EvidenceFile(
                    case_id=re_case.id,
                    original_filename="chat1.txt",
                    stored_path=str(p1),
                    file_type="txt",
                    sha256_hash="1" * 64,
                )
                ev2 = EvidenceFile(
                    case_id=re_case.id,
                    original_filename="chat2.txt",
                    stored_path=str(p2),
                    file_type="txt",
                    sha256_hash="2" * 64,
                )
                session.add_all([ev1, ev2])
                session.flush()

                extract_whatsapp_file(
                    session, case_id=re_case.id, evidence_file_id=ev1.id, file_path=p1
                )
                extract_whatsapp_file(
                    session, case_id=re_case.id, evidence_file_id=ev2.id, file_path=p2
                )
                extract_case_entities(session, re_case.id)
                session.commit()

                # Re-extract ev1: remove Vanished & vanish@example.org, keep Asha without asha@example.org
                p1.write_text("04/05/2026, 10:00 - Asha: Updated text only\n", encoding="utf-8")
                extract_whatsapp_file(
                    session, case_id=re_case.id, evidence_file_id=ev1.id, file_path=p1
                )
                extract_case_entities(session, re_case.id)
                session.commit()

                # Vanished entity has zero EntityMessage links and empty source_message_ids
                vanished_ent = session.exec(
                    select(Entity).where(
                        Entity.case_id == re_case.id,
                        Entity.normalized_value == "vanish@example.org",
                    )
                ).one()
                self.assertEqual(vanished_ent.source_message_ids, [])
                self.assertEqual(
                    session.exec(
                        select(EntityMessage).where(EntityMessage.entity_id == vanished_ent.id)
                    ).all(),
                    [],
                )

                # asha@example.org lost ev1's message but keeps ev2's message link intact
                asha_email = session.exec(
                    select(Entity).where(
                        Entity.case_id == re_case.id,
                        Entity.normalized_value == "asha@example.org",
                    )
                ).one()
                ev2_msgs = session.exec(
                    select(Message).where(Message.evidence_file_id == ev2.id)
                ).all()
                self.assertEqual(len(ev2_msgs), 1)
                self.assertEqual(asha_email.source_message_ids, [ev2_msgs[0].id])
                links = session.exec(
                    select(EntityMessage).where(EntityMessage.entity_id == asha_email.id)
                ).all()
                self.assertEqual([lk.message_id for lk in links], [ev2_msgs[0].id])

    def test_sync_over_500_entities_and_rollback_atomicity(self) -> None:
        with Session(self.engine) as session:
            big_case = Case(case_number="KAAVAL-2099-003", title="OVER_500")
            session.add(big_case)
            session.flush()
            # Generate 650 unique email entities in chunks without hitting SQLite bind limits
            msgs = [
                Message(
                    case_id=big_case.id,
                    source="whatsapp",
                    sender=f"Sender{i}",
                    content=f"email user{i:04d}@example.org",
                )
                for i in range(325)
            ]
            session.add_all(msgs)
            session.flush()

            count = extract_case_entities(session, big_case.id)
            session.commit()
            self.assertEqual(count, 650)
            self.assertEqual(
                len(
                    session.exec(
                        select(EntityMessage).where(EntityMessage.case_id == big_case.id)
                    ).all()
                ),
                650,
            )

            # Rollback during _sync_entity_messages leaves no partial links or stale JSON updates
            extra_msg = Message(
                case_id=big_case.id,
                source="whatsapp",
                sender="RollbackPerson",
                content="rollback@example.org",
            )
            session.add(extra_msg)
            session.flush()
            with patch(
                "app.services.analysis._sync_entity_messages",
                side_effect=RuntimeError("sync failure"),
            ):
                with self.assertRaises(RuntimeError):
                    extract_case_entities(session, big_case.id)
            session.rollback()

            self.assertIsNone(
                session.exec(
                    select(Entity).where(
                        Entity.case_id == big_case.id,
                        Entity.normalized_value == "rollback@example.org",
                    )
                ).first()
            )
            self.assertEqual(
                len(
                    session.exec(
                        select(EntityMessage).where(EntityMessage.case_id == big_case.id)
                    ).all()
                ),
                650,
            )

    def test_add_entity_message_link_idempotent_on_conflict_and_propagates_unrelated_error(self) -> None:
        with Session(self.engine) as session:
            extract_case_entities(session, self.case_id)
            session.commit()

            ent_a = session.exec(
                select(Entity).where(Entity.case_id == self.case_id)
            ).first()
            extra_msg = Message(
                case_id=self.case_id,
                source="whatsapp",
                content="fresh message",
            )
            session.add(extra_msg)
            session.commit()
            session.refresh(extra_msg)

            # Simulate concurrent unique conflict where winner already exists in DB
            winner_row = EntityMessage(
                case_id=self.case_id,
                entity_id=ent_a.id,
                message_id=extra_msg.id,
            )
            with (
                patch.object(Session, "flush", side_effect=IntegrityError(
                    "INSERT INTO entity_messages",
                    {},
                    Exception("UNIQUE constraint failed: entity_messages.entity_id, entity_messages.message_id"),
                )),
                patch.object(Session, "exec") as mock_exec,
            ):
                mock_exec.return_value.first.side_effect = [None, winner_row]
                returned = add_entity_message_link(session, entity=ent_a, message=extra_msg)
                self.assertEqual(returned, winner_row)

            # Unrelated IntegrityError (e.g., FK violation) must NOT be swallowed
            fk_err = IntegrityError(
                "INSERT INTO entity_messages",
                {},
                Exception("FOREIGN KEY constraint failed"),
            )
            with patch.object(Session, "flush", side_effect=fk_err):
                with self.assertRaises(IntegrityError):
                    add_entity_message_link(session, entity=ent_a, message=extra_msg)
            # Outer session remains usable after savepoint rollback
            self.assertIsNotNone(session.get(Entity, ent_a.id))


if __name__ == "__main__":
    unittest.main()
