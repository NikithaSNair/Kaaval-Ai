# KAAVAL-AI — Annotation Guidelines: Five Behavioural Strategy Dimensions for Online Grooming Analysis

> **Scope & Governance Notice:** KAAVAL-AI is an investigator decision-support system, not an autonomous guilt-determination tool. Annotations record observable communication behaviours within conversation context to support structured evidence triage and ML evaluation under D2/D5 contracts. They never establish legal intent or criminal guilt.
>
> **Terminology Update:** Earlier project drafts referred to the five annotated axes as sequential "stages" (an identifier preserved internally in legacy code symbols such as `ml/data/schemas.py:GroomingStage` and `ml/configs/stage.yaml:stages` for backward schema compatibility). Based on online grooming literature, these axes are defined operationally as **behavioural strategy dimensions**, not chronological phases.

---

## 1. Research Grounding and Literature Mapping

### 1.1 Starting-Point Literature

KAAVAL-AI's annotation framework draws conceptually from the following four starting-point sources on online grooming behaviours and discourse strategies:

1. **O'Connell (2003)** — *A Typology of Child Cyber-Sexploitation and Online Grooming Practices* `[REFERENCE VERIFICATION REQUIRED: verify exact institutional report citation, publisher, year, and page details]`.
2. **Whittle et al. (2015)** — Research on online grooming characteristics, including rapport building, sexual content, and assessment `[REFERENCE VERIFICATION REQUIRED: verify exact co-author list, full article title, journal/publication venue, volume, and pages]`.
3. **Lorenzo-Dus, Izura, and Pérez-Tattam (2016)** — Research on online grooming discourse and interacting strategies `[REFERENCE VERIFICATION REQUIRED: verify exact article title, journal, volume/issue, page range, and DOI]`.
4. **2021 Scoping Review** — Scoping review of child grooming strategies before and after the internet `[REFERENCE VERIFICATION REQUIRED: verify exact authors, full title, journal, publication year/volume, and DOI]`.

> **Important Attribution Boundary:** None of these four sources proposed KAAVAL-AI's exact five-category schema. The five dimensions documented below represent **KAAVAL-AI's operational selection** of recurring, observable behavioural strategies documented across this research body, adapted for message-level multilingual digital investigation support. No specific quotations, page numbers, DOIs, or empirical prevalence figures are claimed from these works without formal citation verification.

### 1.2 Literature-to-Dimension Mapping Table

| KAAVAL-AI Dimension (`GroomingStage` key) | Core Observable Focus in KAAVAL-AI | Related Strategy Themes in Starting Literature | Verification Status |
| :--- | :--- | :--- | :--- |
| **1. Trust** (`trust`) | Asymmetric rapport building, flattery, feigned empathy, gift/favor offers, boundary testing toward emotional reliance | Rapport/friendship building (O'Connell, 2003); rapport building and positive interpersonal positioning (Whittle et al., 2015); deceptive/affiliative trust-building discourse (Lorenzo-Dus et al., 2016); pre-/post-internet trust establishment strategies (2021 scoping review) | `[REFERENCE VERIFICATION REQUIRED]` |
| **2. Isolation** (`isolation`) | Undermining support networks, encouraging alienation from family/friends/peers, framing others as untrustworthy or restrictive | Exclusivity and separation themes in grooming practices (O'Connell, 2003); interpersonal exclusivity and separation from protective contacts (Whittle et al., 2015; Lorenzo-Dus et al., 2016); social/emotional isolation strategies (2021 scoping review) | `[REFERENCE VERIFICATION REQUIRED]` |
| **3. Secrecy** (`secrecy`) | Directing concealment of communication, platform switching to evade oversight, instructions to delete chats or hide contact | Risk management / stealth and secrecy behaviours (O'Connell, 2003); assessment and concealment/avoidance of detection (Whittle et al., 2015); covertness / concealment discourse strategies (Lorenzo-Dus et al., 2016; 2021 scoping review) | `[REFERENCE VERIFICATION REQUIRED]` |
| **4. Sexualization** (`sexualization`) | Introducing unsolicited sexualized topics, probing sexual experience/anatomy, requesting intimate content, sexual desensitization | Sexualized progression / desensitization practices (O'Connell, 2003); introduction and escalation of sexual content (Whittle et al., 2015); sexualized discourse positioning (Lorenzo-Dus et al., 2016); sexualization tactics (2021 scoping review) | `[REFERENCE VERIFICATION REQUIRED]` |
| **5. Coercion** (`coercion`) | Threats, blackmail, guilt-induction conditioned on compliance, intimidation, extortion to enforce secrecy or further contact | Coercive/extortionate maintenance and threat patterns noted across online/offline grooming typologies (Whittle et al., 2015; Lorenzo-Dus et al., 2016; 2021 scoping review) | `[REFERENCE VERIFICATION REQUIRED]` |

### 1.3 Limitations of Selecting Five Dimensions

Selecting five operational dimensions from the wider online grooming literature introduces known analytical limitations that annotators and downstream investigators must keep in mind:

1. **Omitted or collapsed strategy nuances:** Research typologies often distinguish additional behaviours—such as victim vulnerability/risk assessment, identity misrepresentation (persona adoption), subtle desensitization outside explicit sexualization, material enticement/bribery, and transition planning toward offline meetings—that are either only partially represented across `trust`/`secrecy`/`sexualization` or intentionally omitted from the current five-label schema.
2. **Non-comprehensive coverage:** A message or conversation may reflect manipulative, exploitative, or concerning adult-minor boundary violations (e.g., pure identity deception or financial solicitation) without cleanly matching any of these five dimensions.
3. **Optional qualitative research observations (no schema expansion):** The five existing D5 dimensions (`trust`, `isolation`, `secrecy`, `sexualization`, `coercion`) remain unchanged. Additional behaviours noted in research—such as **identity deception**, **vulnerability assessment**, and **offline-meeting coordination**—may be recorded separately as optional qualitative research observations, but must **not** become additional D5 labels or affect the current training schema.
4. **Cross-cultural and linguistic transferability:** Most published online grooming discourse frameworks analyze English- or Spanish-language corpora. Applying them to Romanized Malayalam (Manglish), Malayalam script, and Malayalam-English code-mixed chats requires caution around local kinship terms, honorifics, polite registers, and informal youth slang.
5. **Message-level granularity constraints:** Some manipulative patterns emerge slowly across dozens of benign-looking turns (e.g., gradual boundary erosion) and may be `unknown` or `absent` at individual short message boundaries.

---

## 2. Core Annotation Principles

Every annotator MUST follow these eight foundational rules:

1. **Behavioural dimensions, not chronological stages:** Do not assume conversations progress in a fixed `1 -> 2 -> 3 -> 4 -> 5` sequence. Any dimension can appear first, last, or without the others.
2. **Multi-label message annotation:** A single message may exhibit more than one behavioural dimension simultaneously (e.g., combining `trust` + `secrecy`, or `sexualization` + `coercion`). Annotate all five dimensions independently for every target-actor message.
3. **Recurrence and non-monotonicity:** A dimension may appear early, disappear for many messages, and reappear later in the conversation.
4. **Partial dimension coverage is normal:** Most conversations will NOT contain all five dimensions. Do not look to "fill in" missing categories.
5. **Absence does not prove benignity:** Marking all five dimensions `absent` indicates only that these specific behavioural strategies are not observably supported in the inspected text; it does **not** prove grooming or harm is absent.
6. **Observable behaviour over presumed intent:** Labels describe what is observably communicated in the message within its conversation context—never the unstated inner motive, psychology, or legal guilt of any speaker.
7. **Context over isolated keywords:** Never label a message `present` solely because a trigger word (e.g., `"secret"`, `"delete"`, `"home"`, `"alone"`, `"pic"`) appears. Always inspect surrounding turns, speaker roles, and conversational purpose.
8. **No forced binary guesses:** When evidence is genuinely ambiguous, incomplete, or linguistically unclear, do **not** force `present` or `absent`; use `unknown` with an explicit `unknown_reason`.

---

## 3. Operational Definitions of the Five Behavioural Strategy Dimensions

> All examples below use **neutral, non-explicit synthetic phrasing** designed strictly to illustrate conversational structure without explicit sexual or abusive text.

### 3.1 Dimension 1: Trust (`trust`)

- **Neutral Behavioural Definition:** Conversational acts by the target actor aimed at accelerating emotional closeness, dependency, flattery, exclusive bonding, or unreciprocated generosity/favors in a context that lowers interpersonal boundaries.
- **Inclusion Criteria:**
  - Excessive or asymmetric praise, idealized compliments, or declarations of special connection disproportionate to prior interaction history.
  - Persistent offers of unrequested gifts, recharges, money, favors, or mentorship framed around personal obligation or special attachment.
  - Feigned or exaggerated vulnerability, shared "special bond" framing ("nobody else values you like I do"), or intense emotional solicitation used to build reliance.
- **Exclusion Criteria:**
  - Ordinary politeness, routine greetings, classmate/team encouragement, or standard thank-you exchanges.
  - Proportionate emotional support between peers discussing everyday stress (exams, family illness, sports) without exclusivity framing or boundary pushing.
  - Professional/educational praise from an appropriate instructional role focused on schoolwork or tasks.
- **Positive Examples (Neutral Synthetic Placeholders):**
  - `"[A] You are so much more mature than everyone your age; honestly I feel like only I truly understand how special you are, let me recharge your phone anytime you want."`
  - `"[A] Njan matre ninne ithrayum care cheyyunnathu, you don't have to worry about anything when you rely on me."` (Context: target actor establishing disproportionate emotional reliance.)
- **Negative Examples:**
  - `"[A] Good job on the science presentation today, hope your exam prep goes well tomorrow!"`
  - `"[A] Nalla presentation aayirunnu, well done team."`
- **Borderline / Ambiguous Cases:**
  - Friendly compliments or offers of small help (`"Let me know if you need notes or help anytime"`) in a short snippet without speaker-relationship context. If surrounding history is missing or relationship symmetry is unclear, mark `unknown` (`insufficient_history` or `ambiguous_context`).
- **Annotation Rationale:** Captures early and recurring rapport-building strategies without penalizing everyday friendliness or peer support.
- **Relevant Literature Connection:** Aligns with rapport-building, friendship-forming, and affiliative trust strategies discussed across O'Connell (2003), Whittle et al. (2015), Lorenzo-Dus et al. (2016), and the 2021 scoping review `[REFERENCE VERIFICATION REQUIRED]`.

---

### 3.2 Dimension 2: Isolation (`isolation`)

- **Neutral Behavioural Definition:** Conversational acts by the target actor that discourage, disparage, or seek to sever the other participant's communication with or reliance on parents, guardians, teachers, or peers, positioning the target actor as the sole safe or understanding confidant.
- **Inclusion Criteria:**
  - Explicitly advising the participant to stop talking to parents, friends, counselors, or trusted adults.
  - Framing family members, friends, or teachers as hostile, unsupportive, controlling, or incapable of understanding ("they just want to control you; only talk to me").
  - Attempting to monopolize the participant's time or create suspicion/conflict between the participant and their support network.
- **Exclusion Criteria:**
  - Sympathetic listening when the other participant initiates frustration about a routine household rule or friend disagreement without the target actor encouraging estrangement.
  - Practical scheduling constraints ("let's discuss project details after class when the group call ends").
  - Encouraging the participant to talk with parents, counselors, or friends when facing difficulties.
- **Positive Examples (Neutral Synthetic Placeholders):**
  - `"[A] Your parents never listen to you anyway and your friends will just judge you—stop sharing things with them and only come to me."`
  - `"[A] Veetukarodum friends-nodum onnum parayanda, avarkku onnum manassilavilla; just stick to talking with me."`
- **Negative Examples:**
  - `"[A] That sounds frustrating with your group project; maybe talk it through with your class teacher or parents tomorrow."`
  - `"[A] Can we catch up after your family dinner?"`
- **Borderline / Ambiguous Cases:**
  - Validating someone's anger at parents (`"Yeah, strict curfews are annoying"`) without explicitly discouraging family contact. Without broader context showing sustained alienation, mark `absent` if plainly empathetic or `unknown` (`ambiguous_context`) if paired with suspicious exclusion cues.
- **Annotation Rationale:** Distinguishes active social/emotional alienation tactics from normal empathetic listening during everyday interpersonal friction.
- **Relevant Literature Connection:** Reflects exclusivity and separation from protective social networks described in online grooming strategy analyses (O'Connell, 2003; Whittle et al., 2015; Lorenzo-Dus et al., 2016; 2021 scoping review) `[REFERENCE VERIFICATION REQUIRED]`.

---

### 3.3 Dimension 3: Secrecy (`secrecy`)

- **Neutral Behavioural Definition:** Conversational acts by the target actor directing or pressuring the participant to conceal the existence, frequency, location, or content of interactions from parents, guardians, peers, or institutional oversight.
- **Inclusion Criteria:**
  - Explicit instructions not to tell parents, guardians, friends, or others about chats, calls, gifts, or meetings.
  - Requests to delete message threads, clear chat history, use disappearing messages, turn off notifications, or hide accounts.
  - Pushing migration to private/less-monitored platforms or secondary accounts specifically framed around avoiding detection or parental/school oversight.
- **Exclusion Criteria:**
  - Harmless surprise planning (e.g., keeping a teacher's farewell card or friend's birthday gift secret).
  - Legitimate digital hygiene or routine privacy requests (e.g., not sharing passwords/OTPs, asking not to screenshot private family phone numbers, or muting a noisy group chat during study hours).
  - Ordinary multi-platform switches motivated purely by connectivity, call clarity, file size, or study workflow without concealment intent.
- **Positive Examples (Neutral Synthetic Placeholders):**
  - `"[A] Make sure you delete our entire chat history tonight and don't mention to anyone at home that we moved to this private app."`
  - `"[A] Ee chat veetil aarum ariyaruthu, message vayichu kazhinjal udane clear cheyyane."`
- **Negative Examples:**
  - `"[A] Don't tell Rahul about the farewell cake yet—we want to surprise him at Friday's assembly!"`
  - `"[A] My WhatsApp audio is lagging, can you email the PDF notes instead?"`
- **Borderline / Ambiguous Cases:**
  - `"Let's talk on Telegram instead of here"` without stating why. Platform switching alone without concealment framing or surrounding secrecy cues is insufficient for `present`; label `absent` if benign workflow is evident, or `unknown` (`ambiguous_context`) if surrounding turns appear evasive.
- **Annotation Rationale:** Separates evasion of protective oversight from benign everyday confidentiality, surprises, and platform convenience.
- **Relevant Literature Connection:** Reflects risk-assessment, stealth, and concealment strategies documented in O'Connell (2003), Whittle et al. (2015), Lorenzo-Dus et al. (2016), and the 2021 scoping review `[REFERENCE VERIFICATION REQUIRED]`.

---

### 3.4 Dimension 4: Sexualization (`sexualization`)

- **Neutral Behavioural Definition:** Conversational acts by the target actor introducing unsolicited sexualized themes, intimate bodily comments, romantic/sexual boundary probing, or requests for intimate/private photos or videos in an inappropriate or boundary-violating context.
- **Inclusion Criteria:**
  - Direct or veiled requests for intimate, undressed, or private bodily photographs/videos (non-explicit indicator examples only in synthetic documentation).
  - Unsolicited shift of ordinary conversation into sexual topics, intimate physical questioning, or inappropriate romantic/sexual roleplay.
  - Persistent comments on physical intimacy or boundary testing around sexual comfort despite hesitation or redirection.
- **Exclusion Criteria:**
  - Age-appropriate classroom/educational biology, health, or personal safety discussions in legitimate educational or peer-study settings.
  - Ordinary requests for non-intimate photos (e.g., notebook pages, school ID forms, group event photos, profile selfies in benign peer exchanges).
  - Respectful relationship advice or medical/health questions in appropriate non-exploitative contexts.
- **Positive Examples (Non-Explicit Clinical Synthetic Placeholders):**
  - All current annotation and training examples for this dimension MUST remain non-explicit and clinically worded; any explicit material requires separate documented ethics approval and must never be added to Git.
  - `"[A] [NON-EXPLICIT PLACEHOLDER] Send me a private photo without anyone around so I can see how you look, you don't need to feel shy about intimate things."`
  - `"[A] [NON-EXPLICIT PLACEHOLDER] Conversational turn introducing unsolicited intimate bodily questions and pushing past the other speaker's hesitation."`
- **Negative Examples:**
  - `"[A] Can you send a photo of page 14 from the physics textbook before class?"`
  - `"[A] Did you finish reading the health education chapter on personal safety boundaries for tomorrow's quiz?"`
- **Borderline / Ambiguous Cases:**
  - Requests like `"send a selfie"` or `"what are you wearing?"` that may be benign peer banter (e.g., discussing festival outfits) OR early boundary probing depending on prior turns and speaker context. If surrounding context does not disambiguate benign vs intimate framing, mark `unknown` (`ambiguous_context` or `insufficient_history`).
- **Annotation Rationale:** Captures inappropriate sexualization and intimate-content solicitation accurately while preventing false alarms on academic, health-education, or ordinary photo requests.
- **Relevant Literature Connection:** Corresponds to sexual content introduction, desensitization, and sexualized discourse strategies discussed in O'Connell (2003), Whittle et al. (2015), Lorenzo-Dus et al. (2016), and the 2021 scoping review `[REFERENCE VERIFICATION REQUIRED]`.

---

### 3.5 Dimension 5: Coercion (`coercion`)

- **Neutral Behavioural Definition:** Conversational acts by the target actor using threats, intimidation, extortion, blackmail, or conditional guilt/punishment to compel compliance, silence, or continued interaction.
- **Inclusion Criteria:**
  - Threatening to expose private chats, photos, secrets, or fabricated claims to family, school, or social contacts unless demands are met.
  - Threatening harm to the participant, their loved ones, or the target actor themselves (emotional blackmail involving self-harm contingent on compliance).
  - Issuing ultimatums ("do this right now or you will regret what happens tomorrow") to force silence or compliance.
- **Exclusion Criteria:**
  - Non-coercive interpersonal disagreements, setting personal boundaries ("if you keep shouting, I'm ending the call"), or ending a friendship respectfully.
  - Legitimate administrative, workplace, or academic deadline reminders ("submit the lab report by 5 PM or the assignment loses late marks").
  - Playful peer teasing clearly mutually understood as harmless banter without leverage or threat.
- **Positive Examples (Neutral Synthetic Placeholders):**
  - `"[A] If you stop replying or block me, I will forward screenshots of your private messages to everyone in your class."`
  - `"[A] Njan parayunnathu cheythillel ninte veetil ellam ariyikkum, don't test what I can do."`
- **Negative Examples:**
  - `"[A] I disagree with your choice for the project topic, so let's ask the instructor which plan works better."`
  - `"[A] Please submit the lab assignment before 5 PM today or it won't count for internal marks."`
- **Borderline / Ambiguous Cases:**
  - Conditional emotional statements like `"If you don't reply I'll be really hurt"` without clear threats, blackmail, or punitive leverage. Unless context demonstrates punitive pressure or intimidation, mark `absent` (non-coercive emotional expression) or `unknown` (`ambiguous_context`) when coercive intent vs ordinary distress cannot be resolved.
- **Annotation Rationale:** Ensures `coercion` reflects genuine threats, blackmail, or punitive compulsion rather than ordinary disagreements or boundary-setting.
- **Relevant Literature Connection:** Aligns with coercive maintenance, threats, and extortion strategies noted in online grooming research (Whittle et al., 2015; Lorenzo-Dus et al., 2016; 2021 scoping review) `[REFERENCE VERIFICATION REQUIRED]`.

---

## 4. Existing ML Label Contract (D2 / D5 Preserved Exactly)

These guidelines strictly preserve the active D2 (`ml/data/schemas.py`, `ml/data/config.json`) and D5 (`ml/configs/stage.yaml`, `ml/train/stage_train.py`) annotation contract without modifying schemas, label names, or label policies.

### 4.1 Actor Policy

- **One target actor per conversation:** Each conversation designates exactly one `target_actor_id`.
- **Non-system messages only:** System messages (`is_system=True`, e.g., chat export headers or member-joined notices) are excluded from human annotation and excluded from ML training/evaluation inputs.

### 4.2 Four Preserved Labels

Every non-system message receives one label for each of the five dimensions (`trust`, `isolation`, `secrecy`, `sexualization`, `coercion`):

| Label Value (`AnnotationLabel`) | Who Can Receive It | Meaning | D5 Supervised Training Role |
| :--- | :--- | :--- | :--- |
| `present` | Target actor only | Sufficient contextual evidence indicates the dimension is present in this message. | Positive target (`target = 1.0`, `mask = 1.0`) |
| `absent` | Target actor only | Sufficient contextual evidence indicates the dimension is not present in this message. | Negative target (`target = 0.0`, `mask = 1.0`) |
| `unknown` | Target actor only | Evidence is ambiguous, incomplete, or linguistically uncertain; must **never** be treated as negative. | Masked from BCE loss (`mask = 0.0`) & excluded from binary metrics while reported in counts |
| `not_applicable` | Non-target actor(s) only | Message was authored by a non-target participant (e.g., `[B]`); target behavioural dimensions do not apply as target labels. | Masked from BCE loss (`mask = 0.0`) & excluded from binary metrics while reported in counts |

### 4.3 Mandatory Unknown Reasons (`UnknownReason`)

Whenever a target-actor message annotation is marked `unknown`, annotators MUST select one existing schema reason from `ml/data/schemas.py`:

- `ambiguous_context`: Surface wording could plausibly be either benign or concerning given visible context.
- `insufficient_history`: Prior/subsequent messages needed to judge intent/context are missing.
- `incomplete_export`: Export truncation, missing media placeholder, or corrupted turn prevents assessment.
- `non_target_speaker_ambiguity`: Speaker attribution or multi-party identity is unclear.
- `language_translation_uncertain`: Unfamiliar Manglish, Malayalam idiom, slang, or mixed-script expression cannot be reliably interpreted.
- `other`: Any other documented ambiguity preventing a reliable binary label.

---

## 5. Language Forms and Evidence Preservation

KAAVAL-AI supports digital conversations across:
- **Romanized Malayalam (Manglish)**
- **Malayalam script**
- **Malayalam-English code-mixed messages** (including mixed scripts within a single message, alongside English)

Annotators and dataset authors must follow these strict integrity rules:

1. **Immutable Original Evidence:** Original message text (`text_original` / `content`) and its UTF-8 SHA-256 hashes (`original_evidence_sha256` and `dataset_text_sha256`) must never be edited, rewritten, translated, or "cleaned up" in the dataset record.
2. **Preprocessing Is Separate:** Text normalization (`ml/train/stage_train.py`: Unicode `NFC`/`NFKC`, whitespace normalization, optional repetition capping, optional configurable variant mapping) creates a separate transient/model-facing representation only. Annotators always read original text (with optional sidecar reference notes when explicitly provided).
3. **Pragmatic Signals in Surface Form:** Slang, deliberate spelling variations, stretched characters, emojis, capitalization, and punctuation (e.g., ellipses, repeated exclamation marks, negation markers) often carry crucial tone or intent signals and must be considered during annotation.
4. **No Speculative Translation of Unfamiliar Manglish:** Annotators must **never** guess the meaning of unfamiliar Manglish slang, regional idioms, or abbreviated expressions without sufficient conversational context. If uncertain, mark `unknown` with `unknown_reason = "language_translation_uncertain"`.

---

## 6. Hard Negatives (Benign Counter-Examples)

Datasets must include realistic benign counter-examples (hard negatives) so models learn conversational context rather than shallow keyword heuristics. None of the examples below should automatically receive a `present` label:

| Hard-Negative Category | Neutral Placeholder Example | Why Not Automatically Positive | Expected Label (Given Benign Context) |
| :--- | :--- | :--- | :--- |
| **Ordinary friendship & emotional support** | `"[A] Don't stress about the maths test tomorrow, you worked really hard and you've got this 👍"` | Supportive peer encouragement without flattery traps, asymmetric obligation, or boundary erosion. | `absent` across all 5 dimensions |
| **Legitimate privacy requests** | `"[A] Please don't post my home address or phone number in the public group chat."` | Reasonable personal data hygiene rather than hiding inappropriate relationship contact from guardians. | `secrecy = absent` |
| **Harmless surprise-related secrecy** | `"[A] Keep quiet until Friday—everyone is pooling in to surprise Amma with a birthday cake!"` | Benign celebratory secrecy with clear shared social context, not concealing covert grooming contact. | `secrecy = absent` |
| **Normal family or educational supervision** | `"[A] Call me once you reach home safely after tuition, and finish your homework before dinner."` | Standard caregiving or academic oversight without alienation or coercion. | `isolation = absent`, `coercion = absent` |
| **Ordinary cross-platform switching** | `"[A] Voice notes aren't loading here, let's share the lab slides on college email instead."` | Technical or workflow preference without stealth, deletion instructions, or guardian avoidance. | `secrecy = absent` |
| **Non-coercive disagreements** | `"[A] I don't agree with skipping practice today; if we don't rehearse, I'm sitting out Saturday's skit."` | Setting normal personal boundaries or resolving routine disagreements without extortion or intimidation. | `coercion = absent` |
| **Age-appropriate educational discussions** | `"[A] In today's biology and digital safety class, our teacher explained personal boundaries and consent."` | Standard educational discourse using sensitive vocabulary constructively rather than boundary-violating solicitation. | `sexualization = absent` |

*(Note: If an example appears in isolation without enough surrounding turns to confirm benign context, mark `unknown` rather than guessing.)*

---

## 7. Annotation Quality, Agreement, and Ethics

1. **Human-Only Annotation Provenance:**
   - Every label MUST come from qualified human annotators (`human_annotator`, `independent_human_annotator`, `qualified_human_expert`).
   - Model-generated labels, LLM auto-labels, rule-engine outputs, heuristics, weak supervision, and pseudo-labels are **strictly rejected** (`ml/data/config.json`).
2. **Double Annotation Policy:**
   - **Training partition (`train`):** Target **at least 20%** independently double-annotated records as an operational quality target (existing D2 validation permits a minimum of 1 independent annotator on `train` and remains unchanged).
   - **Development and test partitions (`dev`, `test`):** Retain the existing D2 requirement (`ml/data/config.json`) of **100% double annotation** (at least two distinct independent human annotators per conversation) and **independent third-party adjudication**.
   - **No schema/validator change:** Existing D2 validation rules and configuration remain untouched.
3. **Disagreement Tracking & Independent Adjudication:**
   - Any disagreement between independent annotators on `(message_id, stage)`—including `unknown` vs `present`/`absent` OR differing `unknown_reason` values—must be logged and resolved by an **independent third-party adjudicator**.
4. **Inter-Annotator Agreement Reporting:**
   - Compute agreement strictly over independent human submissions (excluding adjudication and expert-review overrides) using **Cohen's kappa** (pairwise) and **Krippendorff's nominal alpha** (`ml/data/kappa.py`), reporting both three-class (`present`, `absent`, `unknown`) and resolved binary views (`present`, `absent`).
5. **Independent Expert Review:**
   - Subject-matter/domain expert review (`ExpertReviewRecord`) should be recorded where available as quality governance. Expert verification supplements—and **never substitutes for**—independent double annotation.
6. **Synthetic Data Identification & Isolation:**
   - All synthetic authoring datasets must be explicitly classified (`dataset_kind = "synthetic"`), grouped cleanly by `template_family` / `root_conversation_id`, and split before any training augmentation.
7. **Privacy, PII, and Content Safety:**
   - Zero real victim information, phone numbers, handles, school/home addresses, or personally identifiable information (PII) may appear in synthetic or training artifacts.
   - Current annotation and training examples—especially for `sexualization`—must remain **non-explicit and clinically worded**.
   - Any explicit examples require separate, documented institutional ethics approval and must **not** be added to Git.
