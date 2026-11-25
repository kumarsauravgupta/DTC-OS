# DELHI TECHNICAL CAMPUS portal (Flask + MongoDB)

## 1. Get a database (about 5 minutes, free)
1. Sign up at mongodb.com/atlas and create a free M0 cluster.
2. Database Access: add a user with a password (avoid the characters @ : / in it).
3. Network Access: add IP address 0.0.0.0/0 for the hackathon.
4. Connect > Drivers: copy the connection string (mongodb+srv://...) and put your password in.

Local alternative: `docker run -d -p 27017:27017 --name mongo mongo:7`, then use `mongodb://localhost:27017`.

## 2. Run
```
python -m venv venv
venv\Scripts\activate          (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env         (Mac/Linux: cp .env.example .env)
```
Open `.env`, paste your connection string into `MONGO_URI`, then:
```
python app.py
```
Open http://localhost:5000. Demo data is created on first start.

## Logins (password for everyone: dtc@campus)
- Student: aarav.sharma@dtc.edu.in
- Faculty: 9000000001
- Librarian: 9000000002

## Collections
students, staff, subjects, log (attendance sheet), assigns, exams, books, issues, complaints, announcements, messages.
If you already ran an earlier version, log in as faculty and click Reset demo data to load the sample announcements and messages.
Uploaded assignment files are saved in the `uploads` folder.

## No database yet?
Put `USE_MOCK=1` in `.env` to run on an in-memory database. Data is lost when the server stops.
