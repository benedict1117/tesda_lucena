# TESDA Course Availability Portal (Django)

Requires Python 3.12+, Django 6.1 and Pillow (`pip install -r requirements.txt`). Migrations are included; after pulling an update just run `python manage.py migrate`.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo                              # optional demo data + demo accounts
python manage.py runserver
```

Open http://127.0.0.1:8000/

Demo accounts (from `seed_demo`):

| Role      | Login              | Password     |
|-----------|--------------------|--------------|
| Admin     | admin@tesda.local  | admin12345   |
| Staff     | staff@tesda.local  | staff12345   |
| Applicant | juan@example.com   | juan12345    |

Change these before any real use. To make your own admin: `python manage.py createsuperuser`
(superusers automatically get the Admin role), or set a user's Role to Admin in **Users → Edit**.

Run the tests with `python manage.py test`.

## Roles

| Role | How it is set | Reach |
|------|---------------|-------|
| Superuser | `createsuperuser` (`is_superuser`) | Everything; always stored with the Administrator role |
| Administrator | Role = Administrator in **Users → Edit** | Whole `/manage/` area, all training centers |
| Staff | Role = Staff **and** an assigned training center | `/manage/` dashboard for their center (more in the next phases) |
| Applicant | Default for registrations (stored value `user`) | Applicant pages |

## Batch statuses

Open, Upcoming, Full and Closed. *Full* is set and cleared automatically from the slot count; *Closed* is set by hand and is never reopened automatically. Batches store training days and start/end time so schedule clashes can be detected.

## Access rules

| Who | What happens |
|-----|--------------|
| Guest | Navigation bar (Home, Courses, Training Centers, About, search, Log in, Sign up) works. Every other button (View batches, Check availability, Enroll...) opens a login-protected page, so the guest is sent to **Log in**, with a Register button. After logging in they return to the page they wanted. |
| Trainee | Lands on the user dashboard. Clicking **Training Centers** redirects to **Courses**. Cannot open `/manage/...` (sent back to their dashboard). |
| Admin | Lands on `/manage/` (sidebar dashboard). Public/trainee pages redirect to the admin dashboard. |

The rules live in `core/decorators.py` (`user_required`, `admin_required`, `public_page`) and
`training_centers` in `core/views.py`.

## Pop-ups and notifications

`static/js/app.js` provides the six pop-ups from your design: Notification, Success, Confirmation,
Course info, Exit (logout) and Information. Django messages automatically show as Success/Information pop-ups.
Notifications are created automatically when an enrollment is received/confirmed/withdrawn, when a batch
schedule changes, and when an admin posts an announcement (Admin → Notifications).

## Replace the placeholders

- `static/img/tesda-logo.svg` – placeholder mark; drop in the official TESDA logo with the same name
  (or update the `<img>` paths).
- `static/img/login-hero.jpg` – photo for the login page (optional; a soft gradient shows until added).


## Forgot password (OTP) – e-mail and SMS

Users reset a password at **Log in → Forgot password?** with a 6-digit code (valid 10 minutes, 5 wrong tries, a new code
every 60 seconds, 5 per hour). While developing, codes are **printed in the terminal** that runs `runserver`.
For real delivery set environment variables before starting the server:

| What | Variables |
|------|-----------|
| E-mail (SMTP) | `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` |
| SMS (Semaphore) | `SMS_BACKEND=semaphore`, `SEMAPHORE_API_KEY`, `SEMAPHORE_SENDER` |

## Announcements, notifications and the calendar

* Announcements/greetings belong to one training center or to everyone. Applicants receive the ones for the center they
  chose (Announcements page) and for every center they are enrolled at. Staff can only post for their own center.
* Each post can allow comments; staff/admins can reply to and remove comments (Announcements → comments icon).
* Notifications open to the full message; the checkbox marks one read/unread; the bell shows the unread count.
* The calendar (`/calendar/`, and `/manage/calendar/` for staff/admins) reads straight from the database, so batch,
  schedule, deadline and announcement-date changes show up immediately.
