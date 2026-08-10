import os
import uuid
from decimal import Decimal
from typing import Dict, List

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user

load_dotenv()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "student-management-secret")
app.config["DYNAMODB_TABLE"] = os.getenv("DYNAMODB_TABLE", "Students")

AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Admin@123")

session = boto3.Session(
    region_name=AWS_REGION,
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
)
dynamodb = session.resource("dynamodb")


class AdminUser(UserMixin):
    def __init__(self, username: str):
        self.id = username
        self.username = username


login_manager = LoginManager(app)
login_manager.login_view = "login"


@login_manager.user_loader
def load_user(user_id: str):
    if user_id == ADMIN_USERNAME:
        return AdminUser(user_id)
    return None


class LocalStore:
    def __init__(self):
        self._items: Dict[str, Dict] = {}

    def scan(self):
        return {"Items": list(self._items.values())}

    def get_item(self, Key):
        return {"Item": self._items.get(Key["student_id"])}

    def put_item(self, Item):
        self._items[Item["student_id"]] = Item
        return {}

    def delete_item(self, Key):
        self._items.pop(Key["student_id"], None)
        return {}


def get_table():
    table_name = app.config["DYNAMODB_TABLE"]
    table = dynamodb.Table(table_name)
    try:
        table.load()
        return table
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
            table = dynamodb.create_table(
                TableName=table_name,
                KeySchema=[{"AttributeName": "student_id", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "student_id", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            table.meta.client.get_waiter("table_exists").wait(TableName=table_name)
            return table
        raise


storage_backend = None


def get_storage_backend():
    global storage_backend
    if storage_backend is not None:
        return storage_backend

    try:
        storage_backend = get_table()
    except Exception as exc:  # pragma: no cover - runtime safety for local demos
        app.logger.warning("DynamoDB is unavailable (%s). Using in-memory storage for this session.", exc)
        storage_backend = LocalStore()
    return storage_backend


table = get_storage_backend()


def list_students() -> List[Dict]:
    response = table.scan()
    return response.get("Items", [])


def get_student(student_id: str):
    response = table.get_item(Key={"student_id": student_id})
    return response.get("Item")


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            user = AdminUser(username)
            login_user(user)
            flash("Welcome back, admin!", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid admin credentials.", "danger")

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    students = list_students()
    total_students = len(students)
    average_attendance = round(sum(int(student.get("attendance", 0)) for student in students) / total_students, 1) if total_students else 0
    average_grade = round(sum(float(student.get("grade", 0)) for student in students) / total_students, 1) if total_students else 0
    return render_template("dashboard.html", students=students, total_students=total_students, average_attendance=average_attendance, average_grade=average_grade)


@app.route("/analytics")
@login_required
def analytics():
    students = list_students()
    attendance_scores = [int(student.get("attendance", 0)) for student in students]
    grade_scores = [float(student.get("grade", 0)) for student in students]
    return render_template(
        "dashboard.html",
        students=students,
        total_students=len(students),
        average_attendance=round(sum(attendance_scores) / len(attendance_scores), 1) if attendance_scores else 0,
        average_grade=round(sum(grade_scores) / len(grade_scores), 1) if grade_scores else 0,
        analytics=True,
    )


@app.route("/students")
@login_required
def students():
    return render_template("students.html", students=list_students())


@app.route("/add", methods=["GET", "POST"])
@login_required
def add_student():
    if request.method == "POST":
        student_id = str(uuid.uuid4())
        item = {
            "student_id": student_id,
            "name": request.form.get("name", ""),
            "email": request.form.get("email", ""),
            "course": request.form.get("course", ""),
            "grade_level": request.form.get("grade_level", ""),
            "attendance": int(request.form.get("attendance", 0) or 0),
            "grade": Decimal(str(request.form.get("grade", 0) or 0)),
        }
        table.put_item(Item=item)
        flash("Student added successfully.", "success")
        return redirect(url_for("students"))
    return render_template("add_student.html")


@app.route("/student/<student_id>/edit", methods=["GET", "POST"])
@login_required
def edit_student(student_id: str):
    student = get_student(student_id)
    if not student:
        flash("Student not found.", "danger")
        return redirect(url_for("students"))

    if request.method == "POST":
        student_id = student.get("student_id")
        student.update(
            {
                "student_id": student_id,
                "name": request.form.get("name", student.get("name", "")),
                "email": request.form.get("email", student.get("email", "")),
                "course": request.form.get("course", student.get("course", "")),
                "grade_level": request.form.get("grade_level", student.get("grade_level", "")),
                "attendance": int(request.form.get("attendance", student.get("attendance", 0)) or 0),
                "grade": Decimal(str(request.form.get("grade", student.get("grade", 0)) or 0)),
            }
        )
        table.put_item(Item=student)
        flash("Student updated successfully.", "success")
        return redirect(url_for("students"))

    return render_template("edit_student.html", student=student)


@app.route("/student/<student_id>/delete", methods=["POST"])
@login_required
def delete_student(student_id: str):
    table.delete_item(Key={"student_id": student_id})
    flash("Student deleted successfully.", "warning")
    return redirect(url_for("students"))


@app.route("/student/<student_id>/attendance", methods=["POST"])
@login_required
def update_attendance(student_id: str):
    student = get_student(student_id)
    if student:
        student["attendance"] = int(request.form.get("attendance", student.get("attendance", 0)) or 0)
        table.put_item(Item=student)
        flash("Attendance updated.", "success")
    return redirect(url_for("students"))


@app.route("/student/<student_id>/grade", methods=["POST"])
@login_required
def update_grade(student_id: str):
    student = get_student(student_id)
    if student:
        student["grade"] = Decimal(str(request.form.get("grade", student.get("grade", 0)) or 0))
        table.put_item(Item=student)
        flash("Grade updated.", "success")
    return redirect(url_for("students"))


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0")