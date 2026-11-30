"""Demo data (one teacher, five students, 3 topics x 10 questions, sample doubts, quiz attempts and
learning activity). Moved verbatim from the original seed.py so there is ONE seeding implementation.

This module only INSERTS rows inside the caller's transaction (it flushes, never commits, never creates or
drops tables). The guarded entry points are `flask seed-demo` and `python seed.py` (see cli.py).
The demo accounts use publicly documented passwords: local development only, never production.
"""

from datetime import datetime, timedelta
import random

from models import db
from models.models import User, Topic, QuizQuestion, Doubt, QuizAttempt, QuizAnswer, LearningActivity
from services.doubt_classifier import classify


def populate_demo_data():
    """Insert the demo dataset into the current session; the caller commits (or rolls back)."""
    # ---------------- Users ----------------
    teacher = User(name="Mr. Arjun Rao", email="teacher@example.com", role="teacher")
    teacher.set_password("Teacher@123")

    student = User(name="Priya Sharma", email="student@example.com", role="student")
    student.set_password("Student@123")

    # A couple of extra students so class analytics look populated
    extra_students = []
    for i, nm in enumerate(["Rohan Gupta", "Ananya Iyer", "Kabir Singh", "Meera Nair"]):
        u = User(name=nm, email=f"student{i+2}@example.com", role="student")
        u.set_password("Student@123")
        extra_students.append(u)

    db.session.add_all([teacher, student] + extra_students)
    db.session.flush()

    # ---------------- Topics ----------------
    topics_data = [
        {
            "title": "Introduction to Machine Learning",
            "description": (
                "An introduction to what machine learning is, how it differs from "
                "traditional programming, and the main categories of ML: supervised, "
                "unsupervised, and reinforcement learning."
            ),
            "objectives": (
                "What is machine learning?\n"
                "Types of machine learning\n"
                "Supervised learning\n"
                "Unsupervised learning"
            ),
            "video_url": "https://www.youtube.com/watch?v=GwIo3gDZCVQ",
            "resource_url": "https://www.geeksforgeeks.org/machine-learning/",
            "questions": [
                ("Machine learning is a subset of which field?", "Artificial Intelligence", "Web Development", "Networking", "Databases", "A"),
                ("Which type of learning uses labeled data?", "Unsupervised", "Supervised", "Reinforcement", "Semi-random", "B"),
                ("Clustering is an example of which learning type?", "Supervised", "Reinforcement", "Unsupervised", "Deep", "C"),
                ("Which algorithm is commonly used for classification?", "Linear Regression", "K-Means", "Logistic Regression", "PCA", "C"),
                ("In reinforcement learning, the learner is called a(n):", "Agent", "Cluster", "Node", "Kernel", "A"),
                ("Which of these is an unsupervised task?", "Spam detection", "Customer segmentation", "House price prediction", "Digit recognition", "B"),
                ("Overfitting happens when a model:", "Performs well on new data", "Learns noise instead of signal", "Underperforms everywhere", "Has too few parameters", "B"),
                ("Which metric is commonly used for classification accuracy?", "MSE", "F1-score", "R-squared", "MAE", "B"),
                ("A training set is used to:", "Test final performance", "Deploy the model", "Fit model parameters", "Visualize results only", "C"),
                ("Which of these is a supervised learning algorithm?", "K-Means", "Decision Tree", "DBSCAN", "PCA", "B"),
            ],
        },
        {
            "title": "Python Programming Basics",
            "description": (
                "Core Python fundamentals including variables, data types, control "
                "flow, functions, and simple data structures like lists and dictionaries."
            ),
            "objectives": (
                "Variables and data types\n"
                "Conditional statements\n"
                "Loops\n"
                "Functions and lists"
            ),
            "video_url": "https://www.youtube.com/watch?v=rfscVS0vtbw",
            "resource_url": "https://docs.python.org/3/tutorial/",
            "questions": [
                ("Which keyword is used to define a function in Python?", "func", "def", "function", "lambda", "B"),
                ("What is the output of type(5.0)?", "int", "float", "str", "bool", "B"),
                ("Which symbol is used for comments in Python?", "//", "#", "--", "/*", "B"),
                ("Which data structure is mutable in Python?", "Tuple", "String", "List", "Frozenset", "C"),
                ("What does len([1,2,3]) return?", "2", "3", "4", "Error", "B"),
                ("Which loop is used when the number of iterations is unknown?", "for", "while", "do-while", "repeat", "B"),
                ("What is the correct file extension for Python files?", ".pt", ".pyt", ".py", ".python", "C"),
                ("Which of these creates a dictionary?", "[]", "()", "{}", "<>", "C"),
                ("What does 'range(5)' generate?", "0 to 4", "1 to 5", "0 to 5", "1 to 4", "A"),
                ("Which keyword handles exceptions in Python?", "catch", "except", "rescue", "handle", "B"),
            ],
        },
        {
            "title": "Data Analysis Fundamentals",
            "description": (
                "Foundational concepts of data analysis: descriptive statistics, "
                "handling missing data, data visualization, and drawing insights "
                "from datasets."
            ),
            "objectives": (
                "Descriptive statistics\n"
                "Handling missing data\n"
                "Data visualization basics\n"
                "Drawing insights from data"
            ),
            "video_url": "https://www.youtube.com/watch?v=r-uOLxNrNk8",
            "resource_url": "https://pandas.pydata.org/docs/getting_started/index.html",
            "questions": [
                ("Which measure represents the middle value of a dataset?", "Mean", "Median", "Mode", "Range", "B"),
                ("What does 'NaN' typically represent in a dataset?", "A negative number", "Missing value", "A string", "Zero", "B"),
                ("Which chart is best for showing distribution of a single variable?", "Histogram", "Pie chart", "Scatter plot", "Line chart", "A"),
                ("Standard deviation measures:", "Central tendency", "Data spread", "Data type", "Sample size", "B"),
                ("Which Python library is widely used for data manipulation?", "pandas", "flask", "requests", "pytest", "A"),
                ("A correlation of 0.9 between two variables suggests:", "No relationship", "Weak relationship", "Strong positive relationship", "Strong negative relationship", "C"),
                ("Which technique can be used to fill missing values?", "Deletion", "Imputation", "Normalization", "Both A and B", "D"),
                ("What does an outlier represent?", "A typical value", "An extreme/unusual value", "A missing value", "The average value", "B"),
                ("Which plot is best to compare two numerical variables?", "Bar chart", "Scatter plot", "Pie chart", "Histogram", "B"),
                ("Data normalization is used to:", "Remove data", "Scale values to a common range", "Delete outliers", "Sort data", "B"),
            ],
        },
    ]

    created_topics = []
    for i, td in enumerate(topics_data):
        topic = Topic(
            title=td["title"],
            description=td["description"],
            objectives=td["objectives"],
            video_url=td["video_url"],
            resource_url=td["resource_url"],
            is_active=True,
            created_at=datetime.utcnow() - timedelta(days=(len(topics_data) - i)),
        )
        db.session.add(topic)
        db.session.flush()

        for qtext, a, b, c, d, correct in td["questions"]:
            db.session.add(QuizQuestion(
                topic_id=topic.id,
                question=qtext,
                option_a=a, option_b=b, option_c=c, option_d=d,
                correct_answer=correct,
            ))
        created_topics.append(topic)

    db.session.flush()

    # ---------------- Sample anonymous doubts ----------------
    sample_doubt_texts = [
        "I don't understand how supervised learning differs from unsupervised learning.",
        "How do I calculate the percentage accuracy of my model?",
        "I get a syntax error in my python code, function is not working.",
        "What is the definition of a variable in programming?",
        "Can you give a real world application of clustering?",
        "Why does overfitting happen and how is it different from underfitting?",
        "What is a NaN value and how do I handle it?",
        "How does a for loop differ from a while loop?",
        "I am completely lost on how gradient descent works, no idea what's happening.",
        "Just a small doubt - what does len() do?",
    ]

    all_students = [student] + extra_students
    for i, text in enumerate(sample_doubt_texts):
        topic = created_topics[i % len(created_topics)]
        stu = all_students[i % len(all_students)]
        category, difficulty = classify(text)
        status = ["New", "Reviewed", "Resolved"][i % 3]
        db.session.add(Doubt(
            student_id=stu.id,
            topic_id=topic.id,
            question=text,
            category=category,
            difficulty=difficulty,
            status=status,
            created_at=datetime.utcnow() - timedelta(hours=i * 3),
        ))

    db.session.flush()

    # ---------------- Sample quiz attempts (for analytics) ----------------
    random.seed(42)
    for stu in all_students:
        for topic in created_topics:
            if random.random() < 0.75:  # not every student attempts every topic
                questions = QuizQuestion.query.filter_by(topic_id=topic.id).all()
                score = random.randint(3, 10)
                attempt = QuizAttempt(
                    student_id=stu.id,
                    topic_id=topic.id,
                    score=score,
                    total_questions=len(questions),
                    percentage=round((score / len(questions)) * 100, 1),
                    completed_at=datetime.utcnow() - timedelta(days=random.randint(0, 5)),
                )
                db.session.add(attempt)
                db.session.flush()
                for idx, q in enumerate(questions):
                    is_correct = idx < score
                    db.session.add(QuizAnswer(
                        attempt_id=attempt.id,
                        question_id=q.id,
                        selected_answer=q.correct_answer if is_correct else "A",
                        is_correct=is_correct,
                    ))

    # Seed activity events so engagement features have useful demo values.
    activity_types = ["topic_view", "quiz_start", "quiz_complete"]
    for stu_idx, stu in enumerate(all_students):
        for topic_idx, topic in enumerate(created_topics):
            for event_idx, event_type in enumerate(activity_types):
                db.session.add(LearningActivity(
                    student_id=stu.id, topic_id=topic.id, activity_type=event_type,
                    created_at=datetime.utcnow() - timedelta(days=(stu_idx + topic_idx + event_idx) % 10)
                ))
        db.session.add(LearningActivity(
            student_id=stu.id, topic_id=created_topics[stu_idx % len(created_topics)].id,
            activity_type="doubt_submitted",
            created_at=datetime.utcnow() - timedelta(days=stu_idx % 7)
        ))

    db.session.flush()

    return {
        "users": 1 + 1 + len(extra_students),
        "topics": len(created_topics),
        "doubts": len(sample_doubt_texts),
        "students_with_attempts": len(all_students),
    }
