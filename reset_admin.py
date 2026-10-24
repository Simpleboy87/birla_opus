from getpass import getpass
from app import create_app
from app.extensions import db
from app.models import Admin

app = create_app()

with app.app_context():
    username = input("Admin username [admin]: ").strip() or "admin"
    user = db.session.scalar(
        db.select(Admin).where(Admin.username == username)
    )

    if not user:
        print("Admin account not found.")
    else:
        password = getpass("Enter new password: ")
        confirm = getpass("Confirm new password: ")

        if len(password) < 8:
            print("Password must be at least 8 characters.")
        elif password != confirm:
            print("Passwords do not match.")
        else:
            user.set_password(password)
            db.session.commit()
            print("Admin password updated successfully!")
