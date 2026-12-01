# 🎓 Smart Student Learning Monitoring System — ML Edition

<p align="center">

  <img src="https://img.shields.io/badge/Python-3.13-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/Flask-Web_Framework-black?style=for-the-badge&logo=flask" />
  <img src="https://img.shields.io/badge/SQLAlchemy-ORM-red?style=for-the-badge" />
  <img src="https://img.shields.io/badge/Machine_Learning-Experimental-purple?style=for-the-badge" />
  <img src="https://img.shields.io/badge/UI-Neo--Futuristic-8A2BE2?style=for-the-badge" />

  <br/>

  **An Intelligent Learning Analytics Platform for Students and Educators**

  *Learn smarter. Monitor progress. Discover insights. Empower education.*

  <br/>

  🌐 **Live Demo:** [Smart Student Learning Monitoring System](https://smart-student-learning-monitor-glp6.onrender.com)

</p>

---

## 🌟 Project Overview

The **Smart Student Learning Monitoring System** is a Flask-powered educational analytics platform designed to help students monitor their learning progress while enabling teachers to understand classroom performance through privacy-aware analytics.

The platform combines:

- 📚 Interactive learning and topic management
- 📝 Automated quiz assessment
- 📊 Student progress monitoring
- 🧠 Experimental Machine Learning risk analysis
- 🔍 Privacy-aware educational analytics
- 📈 Teacher intelligence dashboards
- 🚀 A modern Neo-Futuristic user interface

Built with a strong emphasis on **security, privacy, accessibility, maintainability, and responsible data science**.

> ⚠️ The Machine Learning module is experimental and currently trained on synthetic data. Its predictions are not validated for real-world student outcomes.

---

## ✨ Key Features

### 👨‍🎓 Student Portal

A personalized learning environment that helps students understand and improve their academic progress.

- 📖 Access learning topics and educational resources.
- 📝 Attempt interactive 10-question quizzes.
- 🎯 Receive server-side quiz scoring.
- 📊 Track learning progress over time.
- 🔎 Filter academic progress records.
- 📥 Export personal learning records as CSV.
- 💡 View personalized learning insights.
- 💬 Submit doubts with identity hidden from teachers.

### 👩‍🏫 Teacher Portal

A centralized workspace for managing educational content and monitoring classroom performance.

- 📚 Create and manage learning topics.
- 📝 Create and manage quiz questions.
- 👥 Monitor classroom learning activities.
- 💬 Review student doubts without displayed student names.
- 📊 Explore class-level performance analytics.
- 🔬 Analyze individual quiz questions.
- 📈 Access the Intelligence Overview.
- 🧠 Explore the Data Science Lab.
- 📥 Export privacy-protected aggregate reports.

### 🧠 Machine Learning & Data Science Lab

An experimental ML module designed to demonstrate educational risk analysis and explainable analytics.

**Current capabilities:**

- 🤖 Synthetic-data-based student risk classification.
- 📊 Model evaluation and performance visualization.
- 🔍 Feature analysis.
- 📉 Risk-band visualization.
- 🧪 Experimental learning analytics.
- 📋 Transparent model limitations and audit documentation.

**Important:** The model is not validated for real student-risk prediction. Its outputs must not be used for grading, ranking, disciplinary actions, or consequential educational decisions.

### 🎨 Neo-Futuristic UI/UX

A modern, dark-only interface designed to provide a consistent and accessible experience.

- 🌌 Dark Neo-Futuristic design system.
- 💜 Consistent visual styling.
- 📱 Responsive layouts starting at 320px.
- ⌨️ Keyboard-accessible navigation.
- ♿ Accessibility-focused components.
- ⚡ Modular CSS architecture.
- 🧩 Lightweight vanilla JavaScript.
- 🔐 Content Security Policy-compatible frontend.

---

## 🏗️ System Architecture

The application follows a modular Flask architecture with clear separation of responsibilities.

```text
smart-student-learning-system/
│
├── app.py                  # Application factory and error handlers
├── config.py               # Environment-based configuration
├── models/                 # SQLAlchemy database models
├── models_ml/              # Machine Learning artifacts
├── data/                   # Synthetic training dataset
│
├── migrations/             # Alembic database migrations
│
├── routes/
│   ├── auth/                # Authentication workflows
│   ├── student/             # Student functionality
│   ├── teacher/             # Teacher functionality
│   └── intelligence/        # Analytics and ML interfaces
│
├── services/
│   ├── ml/                  # ML feature engineering and prediction
│   ├── security             # Security utilities
│   ├── privacy              # Privacy enforcement
│   ├── analytics            # Learning analytics
│   ├── exports              # CSV export services
│   ├── ml_eval              # Read-only ML evaluation
│   ├── health               # Health monitoring
│   └── logging              # Redacted application logging
│
├── templates/               # Jinja2 templates
├── static/                  # CSS, JavaScript and frontend assets
├── scripts/                 # Build utilities
├── tests/                   # Automated test suite
│
├── docs/                    # Technical documentation
│
├── requirements.txt
├── requirements-dev.txt
├── constraints.txt
├── Procfile
├── render.yaml
├── gunicorn.conf.py
└── README.md
```

### 🔄 Application Workflow

```text
       👨‍🎓 STUDENTS                 👩‍🏫 TEACHERS
             │                          │
             ▼                          ▼
      Learning Portal             Management Portal
             │                          │
             ▼                          ▼
       Quiz Attempts              Topic & Quiz Setup
             │                          │
             └──────────┬───────────────┘
                        ▼
               🗄️ Flask Application
                        │
                        ▼
                SQLAlchemy ORM
                        │
                        ▼
                 PostgreSQL DB
                        │
             ┌──────────┴──────────┐
             ▼                     ▼
       📊 Analytics           🧠 ML Evaluation
             │                     │
             └──────────┬──────────┘
                        ▼
               📈 Intelligence Lab
```

---

## 🛠️ Technology Stack

| Category | Technologies |
|---|---|
| Backend | 🐍 Python 3.13, Flask |
| Database | 🗄️ SQLAlchemy, PostgreSQL, SQLite |
| Migrations | Alembic |
| Machine Learning | 🤖 scikit-learn |
| Data Processing | NumPy, Pandas |
| Frontend | HTML5, CSS3, JavaScript |
| Templates | Jinja2 |
| Visualization | Chart.js |
| Security | CSRF, CSP, SRI, secure cookies |
| Testing | Pytest |
| Deployment | Render, Neon PostgreSQL |
| Application Server | Gunicorn |
| CI/CD | GitHub Actions |

---

## 🔐 Security & Privacy

Security and responsible data handling are fundamental parts of this project.

### 🛡️ Security Features

- CSRF protection on every POST request.
- Nonce-based Content Security Policy.
- Subresource Integrity for CDN resources.
- Secure, HttpOnly and SameSite production cookies.
- Per-IP and per-account login rate limiting.
- Per-user limits on quiz and doubt submissions.
- Role-based authorization.
- Student record isolation.
- CSV formula-injection protection.
- Redacted application logs.
- Fail-closed production configuration.

### 🔏 Privacy Protection

- Student identities are hidden from teachers when reviewing doubts.
- Small-group analytics suppression.
- Groups containing fewer than `MIN_COHORT_SIZE` students are hidden or merged.
- Production minimum cohort size: **5 students**.
- Students can access and export only their own learning records.
- Teacher reports use aggregate data.

⚠️ **Privacy consideration:** Doubts are not truly anonymous. Their wording or context may indirectly identify students, particularly in small classrooms.

---

## 🧪 Machine Learning — Experimental Module

The current risk-screening model is trained using synthetic educational data.

### 📊 Synthetic Hold-out Evaluation

| Metric | Result |
|---|---:|
| Recall | 0.923 |
| F1 Score | 0.893 |
| ROC-AUC | 0.975 |
| Hold-out samples | 280 |

⚠️ **Critical ML Limitations**

The reported metrics must not be interpreted as real-world model performance.

The ML audit identified:

1. **Synthetic data:** The model was not trained on real student outcomes.
2. **Label leakage:** Four important features depend on the generated target label.
3. **Test-set selection:** Model selection involved the test split.
4. **Train-serve mismatch:** Some simulated feature values cannot be generated by the live feature definitions.
5. **Uncalibrated risk bands:** Risk probabilities have not been validated or calibrated.
6. **Limited explainability:** Current explanations use transparent threshold rules, not SHAP.
7. **Unvalidated doubt classifier:** The classifier is not used by any application route and has no valid evaluation.

**Responsible AI principle:** The current ML implementation is an educational research prototype, not a production-ready student-risk assessment system.

📄 Full technical assessment: `docs/ML_AUDIT.md`

---

## 🧰 Installation & Local Development

### 📋 Prerequisites

- Python 3.13
- Git
- pip
- SQLite for local development
- PostgreSQL for production and full integration testing

### 1️⃣ Clone the Repository

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
cd smart-student-learning-system
```

### 2️⃣ Create a Virtual Environment

**Windows PowerShell:**

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```

**Linux / macOS:**

```bash
python -m venv venv
source venv/bin/activate
```

### 3️⃣ Install Dependencies

```bash
pip install -r requirements.txt -c constraints.txt
```

### 4️⃣ Configure Environment

**Windows PowerShell:**

```powershell
$env:APP_ENV = "development"
```

**Linux / macOS:**

```bash
export APP_ENV=development
```

`APP_ENV` is mandatory. The application refuses to start without it.

### 5️⃣ Apply Database Migrations

```bash
flask --app app db upgrade
```

### 6️⃣ Add Optional Demo Data

```bash
python seed.py
```

⚠️ The seed script refuses to run against a database that already contains data.

### 7️⃣ Start the Application

```bash
python app.py
```

🌐 Open: http://127.0.0.1:5000

**Development-only demo credentials:**

| Role | Email | Password |
|---|---|---|
| Student | student@example.com | Student@123 |
| Teacher | teacher@example.com | Teacher@123 |

⚠️ Never use these credentials in production.

---

## 🧪 Testing & Quality Assurance

The project includes an extensive automated testing suite covering application functionality, security, privacy, database behavior, and ML-related workflows.

### Run SQLite Tests

```bash
pip install -r requirements-dev.txt -c constraints.txt

$env:APP_ENV = "testing"

pytest tests -q
```

### Run Full PostgreSQL Tests

Requires a disposable PostgreSQL server.

```powershell
$env:APP_ENV = "testing"

$env:TEST_POSTGRES_URL = "postgresql://postgres@127.0.0.1:5432/postgres"

$env:REQUIRE_POSTGRES_TESTS = "1"

pytest tests -q -rs
```

With `REQUIRE_POSTGRES_TESTS=1`, an unreachable PostgreSQL server is treated as a test failure rather than silently skipping PostgreSQL tests.

### 🏆 Quality Highlights

- Approximately 1,220 automated tests.
- SQLite-based test coverage.
- PostgreSQL integration testing.
- Security and privacy regression tests.
- Accessibility-focused tests.
- ML audit and validation checks.
- Migration and application health checks.

---

## 🚀 Deployment

The repository contains deployment configuration for a Render-hosted application with an external Neon PostgreSQL database.

### Deployment Components

| Component | Purpose |
|---|---|
| `Procfile` | Application startup |
| `render.yaml` | Render service configuration |
| `gunicorn.conf.py` | Production server configuration |
| `.github/workflows/ci.yml` | Automated CI pipeline |
| Neon PostgreSQL | External production database |

### ⚙️ Required Production Configuration

| Environment Variable | Requirement |
|---|---|
| `APP_ENV` | `production` |
| `SECRET_KEY` | Random secret, minimum 32 characters |
| `DATABASE_URL` | PostgreSQL with `sslmode=require` |
| `ALLOWED_HOSTS` | Production hostname |
| `MIN_COHORT_SIZE` | Minimum 5 |
| `TRUSTED_PROXY_COUNT` | Verified proxy configuration |

Production startup rejects unsafe settings, including enabling automatic database creation, public teacher signup, web retraining, or Flask debug mode.

📌 Deployment configuration is prepared, but a complete real-hosting deployment verification has not been performed.

Live demonstration: https://smart-student-learning-monitor-glp6.onrender.com

---

## 🩺 Application Health Monitoring

Two health endpoints are available:

| Endpoint | Purpose |
|---|---|
| `/health/live` | Checks whether the application process is running |
| `/health/ready` | Checks database connectivity and migration revision |

These endpoints support operational monitoring and deployment health checks.

---

## 📚 Documentation

Detailed technical documentation is maintained in the `docs/` directory.

| Document | Description |
|---|---|
| `CONFIGURATION.md` | Environment variables and configuration |
| `SECURITY.md` | Application security architecture |
| `PRIVACY.md` | Privacy and analytics safeguards |
| `MIGRATIONS.md` | Database migration procedures |
| `DEPLOYMENT.md` | Deployment instructions |
| `OPERATIONS.md` | Operational guidance |
| `PRODUCTION_CHECKLIST.md` | Production readiness checklist |
| `ACCESSIBILITY_CHECKLIST.md` | Accessibility requirements |
| `ML_AUDIT.md` | Machine Learning audit |
| `DESIGN_SYSTEM.md` | UI/UX design standards |
| `DELETION_POLICY.md` | Data deletion policy |
| `DATA_MIGRATION.md` | Data migration guidance |
| `CLI.md` | Command-line interface |
| `PHASE9_FINAL_AUDIT.md` | Final engineering audit |

---

## ⚠️ Known Limitations

The following areas require further engineering and validation:

- 📱 No real-device or screen-reader testing.
- ⚡ No formal load or stress testing.
- 🔄 In-memory rate limiting, suitable only for the current single-worker deployment configuration.
- 📧 No email verification.
- 🔑 No password-reset workflow.
- 🔐 Signup password minimum is currently six characters.
- 🗑️ No automatic data-retention mechanism.
- 👤 No self-service data deletion.
- ☁️ Real-hosting deployment has not been fully exercised.
- 🧠 ML predictions are not validated against real student outcomes.

See `docs/PHASE9_FINAL_AUDIT.md` for the detailed findings.

---

## 🔮 Future Enhancement Roadmap

Potential improvements for future versions:

- [ ] 📊 Real-world educational dataset research and validation.
- [ ] 🧠 Leakage-free ML training and independent evaluation.
- [ ] 📈 Probability calibration and explainable AI.
- [ ] 🔔 Intelligent learning recommendations.
- [ ] 📧 Email verification and password recovery.
- [ ] 🔐 Stronger authentication and account security.
- [ ] 🗑️ Automated data retention and deletion workflows.
- [ ] ⚡ Distributed rate limiting using Redis.
- [ ] 🧪 Performance, load, and stress testing.
- [ ] ♿ Real screen-reader and accessibility testing.
- [ ] 📱 Progressive Web App support.
- [ ] 📊 Advanced classroom intelligence dashboards.

---

## 🎯 Project Objectives

This project demonstrates the practical integration of:

- Full-stack Python development.
- Database architecture and ORM design.
- Secure web application engineering.
- Educational data analytics.
- Experimental Machine Learning.
- Privacy-aware data processing.
- Automated software testing.
- Deployment and operational readiness.
- Modern UI/UX engineering.

It aims to demonstrate how software engineering, analytics, and responsible AI principles can work together in an educational technology platform.

---

## 👨‍💻 Author

**CHALUKYA B.**

🎓 Computer Science & Engineering  
💻 Data Science | Machine Learning | Artificial Intelligence | Software Development

🔗 **Portfolio:** https://chalu-2810.github.io/PORTFOLIO/

🐙 **GitHub:** https://github.com/Chalu-2810

---

## ⭐ Support the Project

If you find this project interesting:

- ⭐ Star the repository.
- 🍴 Fork it and explore the implementation.
- 🐛 Report issues and suggest improvements.
- 💡 Contribute ideas for responsible educational analytics.

---

<p align="center">

  **🚀 Smart Learning. Intelligent Analytics. Responsible AI.**

  *Built with ❤️ using Python, Flask, SQLAlchemy and Machine Learning.*

</p>
