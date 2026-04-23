from flask import Flask, render_template, request, redirect, session, url_for, send_file, Response
import sqlite3
import bcrypt
import requests
import zipfile
from io import BytesIO
import base64
import os
import uuid
os.makedirs("temp", exist_ok=True)

GITHUB_CLIENT_ID = "Ov23liKEzUGCYn9vl4mU"
GITHUB_CLIENT_SECRET = "682698a6589c5a4967e82715694dccd2e5ce480e"

app = Flask(__name__)
app.secret_key = "my_super_secret_key_very_secure_2026"

app.config["SESSION_PERMANENT"] = False
app.config["SESSION_TYPE"] = "filesystem"


# ---------------- DATABASE ----------------
def get_db():
    conn = sqlite3.connect("users.db")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            username TEXT,
            password BLOB,
            github_token TEXT
        )
    """)

    conn.commit()
    conn.close()


# ---------------- LANDING ----------------
@app.route("/")
def landing():
    return render_template("landing.html")



# ---------------- AUTH ----------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        email = request.form["email"]
        username = request.form["username"]
        password = bcrypt.hashpw(request.form["password"].encode(), bcrypt.gensalt())

        conn = get_db()
        cursor = conn.cursor()

        try:
            cursor.execute(
                "INSERT INTO users (email, username, password) VALUES (?, ?, ?)",
                (email, username, password)
            )
            conn.commit()
            return redirect(url_for("login"))
        except:
            return "User already exists"
        finally:
            conn.close()

    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]

        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE email=?", (email,))
        user = cursor.fetchone()
        conn.close()

        if user and bcrypt.checkpw(password.encode(), user["password"]):
            session["user"] = user["email"]
            session["username"] = user["username"]

            if user["github_token"]:
                session["github_token"] = user["github_token"]

            return redirect(url_for("dashboard"))

        return render_template("login.html", error="Invalid email or password")

    return render_template("login.html")



# ---------------- DASHBOARD ----------------
@app.route("/dashboard")
def dashboard():
    if "user" not in session:
        return redirect(url_for("login"))

    return render_template("dashboard.html", username=session["username"])


# ---------------- TEMPLATES PAGE ----------------
@app.route("/templates")
def portfolio_templates():
    if "user" not in session:
        return redirect(url_for("login"))

    return render_template("templates.html")





# ---------------- LOGOUT ----------------
@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("landing"))


# ---------------- GITHUB LOGIN ----------------
@app.route("/github/login")
def github_login():
    # Store current user if in session, otherwise allow anonymous GitHub login
    if "user" in session:
        session["oauth_user"] = session["user"]
        # Clear previous connection
        session.pop("github_token", None)
        
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET github_token=NULL WHERE email=?",
            (session["user"],)
        )
        conn.commit()
        conn.close()
    
    url = f"https://github.com/login/oauth/authorize?client_id={GITHUB_CLIENT_ID}&scope=repo"
    return redirect(url)

# ---------------- CREATE PORTFOLIO ----------------
@app.route("/create_portfolio", methods=["GET", "POST"])
def create_portfolio():
    if "user" not in session:
        return redirect(url_for("login"))

    template = request.args.get("template")

    if request.method == "POST":
        data = request.form.to_dict()
        selected_template = request.form.get("selected_template")

        rendered_html = render_template(
            f"templates_portfolio/{selected_template}.html",
            data=data
        )

        # ✅ SAVE FILE INSTEAD OF SESSION
        filename = f"portfolio_{uuid.uuid4().hex}.html"
        filepath = os.path.join("temp", filename)

        os.makedirs("temp", exist_ok=True)

        with open(filepath, "w", encoding="utf-8") as f:
            f.write(rendered_html)

        # store the portfolio file in session
        session["portfolio_file"] = filepath
        session.modified = True  # ✅ Explicitly mark session as modified

        # download button and deploy button
        button_group = """
<div style="position:fixed;top:20px;right:20px;z-index:9999;display:flex;flex-direction:column;gap:10px;">
    <form action="/download_source" method="GET" style="margin:0;">
        <button type="submit"
            style="padding:10px 15px;background:#007bff;color:white;border:none;cursor:pointer;border-radius:5px;font-weight:bold;width:100%;min-width:150px;">
            Download Source Code
        </button>
    </form>
    <a href="/github/login"
       style="padding:10px 15px;background:#28a745;color:white;border:none;cursor:pointer;border-radius:5px;font-weight:bold;text-decoration:none;text-align:center;display:block;">
        Deploy to GitHub
    </a>
</div>
"""

        lower_html = rendered_html.lower()

        if "</body>" in lower_html:
            final_html = rendered_html.replace("</body>", button_group + "</body>")
        else:
            final_html = rendered_html + button_group

        # ✅ Return as proper Response with correct headers
        response = Response(final_html, mimetype='text/html')
        return response

    return render_template("create_portfolio.html", template=template)

# ---------------- GITHUB CALLBACK ----------------
@app.route("/github/callback")
def github_callback():
    code = request.args.get("code")

    token_res = requests.post(
        "https://github.com/login/oauth/access_token",
        headers={"Accept": "application/json"},
        data={
            "client_id": GITHUB_CLIENT_ID,
            "client_secret": GITHUB_CLIENT_SECRET,
            "code": code
        }
    )

    token = token_res.json().get("access_token")

    user_email = session.get("user") or session.get("oauth_user")

    session["github_token"] = token

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE users SET github_token=? WHERE email=?",
        (token, user_email)
    )
    conn.commit()
    conn.close()

    return redirect(url_for("dashboard"))

# ---------------- PUSH TO GITHUB ----------------
@app.route("/push_to_github", methods=["POST"])
def push_to_github():
    if "user" not in session:
        return redirect(url_for("login"))

    token = session.get("github_token")

    if not token:
        return redirect(url_for("github_login"))

    repo_name = request.form["repo_name"]
    files = request.files.getlist("files")

    headers = {"Authorization": f"token {token}"}

    requests.post(
        "https://api.github.com/user/repos",
        headers=headers,
        json={"name": repo_name}
    )

    username = requests.get(
        "https://api.github.com/user",
        headers=headers
    ).json()["login"]

    # ZIP support
    if len(files) == 1 and files[0].filename.endswith(".zip"):
        zip_file = zipfile.ZipFile(BytesIO(files[0].read()))

        for file_name in zip_file.namelist():
            if file_name.endswith("/"):
                continue

            content = zip_file.read(file_name)
            encoded = base64.b64encode(content).decode()

            requests.put(
                f"https://api.github.com/repos/{username}/{repo_name}/contents/{file_name}",
                headers=headers,
                json={"message": "upload", "content": encoded}
            )
    else:
        # Folder upload
        for file in files:
            filename = file.filename
            content = file.read()
            encoded = base64.b64encode(content).decode()

            requests.put(
                f"https://api.github.com/repos/{username}/{repo_name}/contents/{filename}",
                headers=headers,
                json={"message": "upload", "content": encoded}
            )

    import time
    time.sleep(3)

    # Enable GitHub Pages
    pages_res = requests.post(
        f"https://api.github.com/repos/{username}/{repo_name}/pages",
        headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json"
        },
        json={
            "source": {
                "branch": "main",
                "path": "/"
            }
        }
    )

    print("Pages API Response:", pages_res.text)

    # Live site URL
    live_url = f"https://{username}.github.io/{repo_name}"
    repo_url = f"https://github.com/{username}/{repo_name}"

    return f"""
    <h2>🚀 Portfolio Deployed Successfully!</h2>

    <p><b>GitHub Repo:</b></p>
    <a href="{repo_url}" target="_blank">{repo_url}</a>

    <br><br>

    <p><b>🌐 Live Portfolio:</b></p>
    <a href="{live_url}" target="_blank">{live_url}</a>

    <br><br>
    <p>⚠️ Note: It may take 10–30 seconds for the site to go live.</p>
    """

# ---------------- DOWNLOAD SOURCE ----------------
@app.route("/download_source")
def download_source():

    filepath = session.get("portfolio_file")   # ✅ now full path

    if not filepath:
        return "No portfolio found! Create portfolio first."

    if not os.path.exists(filepath):
        return "File not found!"

    with open(filepath, "r", encoding="utf-8") as f:
        html_content = f.read()

    zip_buffer = BytesIO()

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zipf:
        zipf.writestr("index.html", html_content)
        zipf.writestr("style.css", "body { font-family: Arial; }")
        zipf.writestr("script.js", "console.log('Portfolio Loaded');")

    zip_buffer.seek(0)

    return send_file(
        zip_buffer,
        as_attachment=True,
        download_name="portfolio.zip",
        mimetype="application/zip"
    )
# ---------------- MAIN ----------------
if __name__ == "__main__":
    init_db()
    app.run(debug=True)