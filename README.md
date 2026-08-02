# Kaaval-Ai
Ai assisted tech for online grooming detection 
# ACPIA: Agentic Child Protection Investigation Assistant

**An AI-Powered Investigation Platform for Online Grooming Detection and Digital Evidence Analysis**  
Designed for Kerala Police Cyber Cells

---

## Overview

ACPIA is an end-to-end AI investigation assistance platform that helps police officers analyze digital evidence extracted from seized devices. After forensic tools (Cellebrite / Magnet AXIOM) export chats, images, voice notes, browser history and other files, investigators upload them into ACPIA.

The system automatically:
- Parses multi-format evidence
- Extracts entities and builds a knowledge graph
- Detects grooming indicators using a fine-tuned model
- Reconstructs investigation timelines
- Answers investigator questions via RAG
- Generates structured, evidence-linked PDF reports

**ACPIA does not decide guilt.** It surfaces indicators, evidence, and explanations so that the human investigator remains fully in control.

---

## Objectives

1. Upload forensic evidence packages
2. Automatically parse chats, images (OCR), and voice notes (STT)
3. Detect and explain online grooming indicators
4. Correlate entities across multiple evidence sources (Knowledge Graph)
5. Reconstruct chronological timelines
6. Provide Investigator Q&A over the case evidence
7. Generate professional PDF investigation reports

---

## Architecture (Agentic Pipeline)
Evidence Upload
↓
Evidence Agent          → File validation + SHA-256 hashing
↓
Parsing Agent           → Chat parsers + PaddleOCR + faster-whisper
↓
Entity Extraction Agent → Persons, phones, usernames, locations...
↓
Knowledge Graph Agent   → NetworkX correlation
↓
Detection Agent         → Fine-tuned DeBERTa-v3
↓
Timeline Agent
↓
Explanation Agent       → RAG + Qwen2.5-7B
↓
Report Agent            → Structured PDF
↓
Dashboard
text---

## Tech Stack

| Component              | Technology                  |
|------------------------|-----------------------------|
| Backend                | FastAPI                     |
| Frontend               | Next.js (or Streamlit MVP)  |
| Database               | PostgreSQL + SQLModel       |
| Vector Store           | ChromaDB                    |
| Knowledge Graph        | NetworkX                    |
| OCR                    | PaddleOCR                   |
| Speech-to-Text         | faster-whisper              |
| Grooming Detection     | Fine-tuned DeBERTa-v3-base  |
| Report / RAG LLM       | Qwen2.5-7B-Instruct         |
| Orchestration          | LangGraph                   |
| PDF Generation         | ReportLab                   |

---

## Dataset Strategy

**Training**
- PAN-12 Sexual Predator Identification dataset (Zenodo)

**Demonstration & Evaluation**
- ACPIA Synthetic Investigation Dataset v1  
  (8–12 complete multi-source cases containing WhatsApp, Telegram, images, voice notes, browser history, etc.)

---

## Project Structure
acpia/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── api/
│   │   ├── agents/
│   │   ├── models/
│   │   ├── services/
│   │   └── core/
│   └── requirements.txt
├── frontend/
├── data/
│   ├── pan12/
│   └── synthetic/
├── notebooks/
├── docs/
└── README.md
text---

## Development Roadmap

**Phase 1 – Core Intelligence**
- PAN-12 preprocessing & DeBERTa fine-tuning
- Entity extraction + Knowledge Graph
- Timeline reconstruction

**Phase 2 – Full Platform**
- Evidence upload & multi-format parsing
- Multi-agent orchestration (LangGraph)
- RAG Investigator Q&A
- PDF report generation
- Interactive dashboard

---

## Research Contribution

Existing systems either extract digital evidence or perform conversation classification.  
ACPIA integrates fine-tuned grooming detection, multi-source evidence correlation, knowledge graphs, explainable AI, RAG-based investigator assistance, and automated report generation into a unified investigation platform designed for real police workflows.

---

## Important Notes

- The system is **advisory only**. All final decisions remain with the investigating officer.
- Original evidence files are never modified. Every finding is linked to its source with cryptographic hashes.
- No real-time monitoring, live interception, or predictive policing features are included.

---

## License

This project is developed as a major academic project.  
Dataset usage follows the respective licenses of PAN-12 and any synthetic data created for research purposes.