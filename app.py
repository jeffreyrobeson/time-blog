import os, sqlite3, uuid, hashlib, re
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, jsonify, send_from_directory, abort, session
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, 'static', 'uploads')
DB_PATH = os.path.join(BASE_DIR, 'blog.db')
ALLOWED_EXT = {'png','jpg','jpeg','gif','webp','mp4','webm','mov','mp3','pdf'}

# SECRET_KEY 必须显式提供，禁止回退到随机值（随机值会导致重启后所有 session 失效，
# 也无法稳定签发 cookie）。
SECRET_KEY = os.getenv('SECRET_KEY')
if not SECRET_KEY:
    raise RuntimeError('SECRET_KEY 未配置：请在 .env 中设置 SECRET_KEY')

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB
os.makedirs(UPLOAD_DIR, exist_ok=True)

# 旧版密码使用裸 SHA-256（无盐）。此处用于登录时识别旧哈希并在校验通过后渐进升级到 werkzeug 哈希。
def _legacy_sha256(pwd):
    return hashlib.sha256(pwd.encode()).hexdigest()

def _is_legacy_hash(h):
    """64 位十六进制即视为旧版无盐 SHA-256。"""
    return bool(h) and len(h) == 64 and all(c in '0123456789abcdef' for c in h.lower())

def verify_password(pwd, stored_hash):
    """先按 werkzeug 校验；命中旧格式则按裸 SHA-256 校验。返回 (是否通过, 是否需要升级)。"""
    if not stored_hash:
        return False, False
    if _is_legacy_hash(stored_hash):
        return _legacy_sha256(pwd) == stored_hash, True
    return check_password_hash(stored_hash, pwd), False

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def query_all(sql, params=()):
    """执行查询并关闭连接，返回 dict 列表。"""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

def query_one(sql, params=()):
    conn = get_db()
    try:
        r = conn.execute(sql, params).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()

def execute(sql, params=()):
    conn = get_db()
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()

def get_settings():
    return {r['key']: r['value'] for r in query_all('SELECT * FROM settings')}

def init_db():
    conn = get_db()
    try:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                date TEXT NOT NULL,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                media_type TEXT DEFAULT 'text',
                media_url TEXT,
                location TEXT,
                tags TEXT,
                is_published INTEGER DEFAULT 1,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT DEFAULT 'admin',
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS media (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                original_name TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size INTEGER,
                url TEXT NOT NULL,
                uploaded_by TEXT,
                created_at TEXT
            );
            INSERT OR IGNORE INTO settings VALUES ('site_title', '光阴·我的人生'), ('site_subtitle', '用时间记录生命'), ('about_text', ''), ('total_visits', '0');
        ''')
        conn.commit()
    finally:
        conn.close()

init_db()

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    """要求当前登录用户具有 admin 角色。避免普通用户越权管理用户。"""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            abort(403)
        return f(*args, **kwargs)
    return decorated

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXT

def current_user_id():
    return session.get('user_id')

@app.before_request
def bump_visits():
    """统一访问计数，消除各路由里重复的 +1 写库逻辑。"""
    if request.endpoint in ('static', 'login', 'logout'):
        return
    conn = get_db()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key='total_visits'").fetchone()
        total = int(row['value']) if row else 0
        conn.execute("UPDATE settings SET value=? WHERE key='total_visits'", (str(total + 1),))
        conn.commit()
    finally:
        conn.close()


@app.route('/')
def index():
    entries = query_all('SELECT * FROM entries WHERE is_published=1 ORDER BY date DESC')
    settings = get_settings()

    timeline = {}
    for e in entries:
        timeline.setdefault(f"{e['year']}", []).append(e)
    years = sorted(timeline.keys(), reverse=True)
    return render_template('index.html', timeline=timeline, years=years, settings=settings)

@app.route('/entry/<int:entry_id>')
def entry_detail(entry_id):
    entry = query_one('SELECT * FROM entries WHERE id=? AND is_published=1', (entry_id,))
    if not entry:
        abort(404)
    return render_template('detail.html', entry=entry, settings=get_settings())

@app.route('/blog')
def blog_index():
    """全部文章索引页，支持按年和标签过滤"""
    year_filter = request.args.get('year', '')
    tag_filter = request.args.get('tag', '')

    conditions = ['is_published=1']
    params = []
    if year_filter:
        conditions.append('year=?')
        params.append(int(year_filter))
    if tag_filter:
        conditions.append('tags LIKE ?')
        params.append(f'%{tag_filter}%')

    where = ' AND '.join(conditions)
    entries = query_all(f'SELECT * FROM entries WHERE {where} ORDER BY date DESC', params)
    all_years = sorted({e['year'] for e in query_all('SELECT DISTINCT year FROM entries WHERE is_published=1')}, reverse=True)

    all_tags = set()
    for e in query_all('SELECT tags FROM entries WHERE is_published=1 AND tags IS NOT NULL AND tags != ""'):
        for t in re.split(r'[,#]', e['tags']):
            t = t.strip()
            if t:
                all_tags.add(t)
    all_tags = sorted(all_tags)

    return render_template('blog.html', entries=entries, all_years=all_years, all_tags=all_tags,
                          year_filter=year_filter, tag_filter=tag_filter, settings=get_settings())

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        user = get_user(request.form.get('username', ''))
        pwd = request.form.get('password', '')
        ok, needs_upgrade = False, False
        if user:
            ok, needs_upgrade = verify_password(pwd, user['password_hash'])
        if not user or not ok:
            return render_template('admin/login.html', error='用户名或密码错误')
        # 渐进升级：旧版无盐 SHA-256 哈希在登录成功后升级为 werkzeug 哈希。
        if needs_upgrade:
            new_hash = generate_password_hash(pwd)
            execute('UPDATE users SET password_hash=? WHERE id=?', (new_hash, user['id']))
        session['logged_in'] = True
        session['username'] = user['username']
        session['role'] = user['role']
        session['user_id'] = user['id']
        return redirect(url_for('admin'))
    return render_template('admin/login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

@app.route('/admin')
@login_required
def admin():
    entries = query_all('SELECT * FROM entries ORDER BY date DESC')
    return render_template('admin/dashboard.html', entries=entries, settings=get_settings())

@app.route('/admin/new', methods=['GET', 'POST'])
@login_required
def new_entry():
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if request.method == 'POST':
        title = request.form['title']
        content = request.form['content']
        date_str = request.form['date']
        dt = datetime.strptime(date_str, '%Y-%m-%d')
        location = request.form.get('location', '')
        tags = request.form.get('tags', '')
        is_pub = int(request.form.get('is_published', 1))
        media_url = request.form.get('media_url', '')
        media_type = request.form.get('media_type', '') or ('photo' if media_url else 'text')
        execute('INSERT INTO entries (title,content,date,year,month,media_type,media_url,location,tags,is_published,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (title, content, date_str, dt.year, dt.month, media_type, media_url, location, tags, is_pub, now))
        return redirect(url_for('admin'))
    return render_template('admin/edit.html', entry=None, settings=get_settings())

@app.route('/admin/upload', methods=['POST'])
@login_required
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': 'no file'}), 400
    f = request.files['file']
    if f.filename == '' or not allowed_file(f.filename):
        return jsonify({'error': 'invalid file'}), 400
    ext = f.filename.rsplit('.', 1)[1].lower()
    name = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(UPLOAD_DIR, name)
    f.save(path)
    url = f"/static/uploads/{name}"
    size = os.path.getsize(path)
    file_type = 'video' if ext in {'mp4','webm','mov'} else 'image' if ext in {'png','jpg','jpeg','gif','webp'} else 'file'
    execute('INSERT INTO media (filename, original_name, file_type, file_size, url, uploaded_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (name, f.filename, file_type, size, url, session.get('username'), datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
    return jsonify({'url': url, 'name': name, 'type': file_type, 'size': size})

@app.route('/admin/media')
@login_required
def media_manager():
    files = query_all('SELECT * FROM media ORDER BY created_at DESC')
    return render_template('admin/media.html', files=files, settings=get_settings())

@app.route('/admin/media/delete/<int:media_id>', methods=['POST'])
@login_required
def delete_media(media_id):
    f = query_one('SELECT * FROM media WHERE id=?', (media_id,))
    if f:
        filepath = os.path.join(UPLOAD_DIR, f['filename'])
        if os.path.exists(filepath):
            os.remove(filepath)
        execute('DELETE FROM media WHERE id=?', (media_id,))
    return redirect(url_for('media_manager'))

@app.route('/admin/edit/<int:entry_id>', methods=['GET', 'POST'])
@login_required
def edit_entry(entry_id):
    if request.method == 'POST':
        title = request.form['title']
        content = request.form['content']
        date_str = request.form['date']
        dt = datetime.strptime(date_str, '%Y-%m-%d')
        location = request.form.get('location', '')
        tags = request.form.get('tags', '')
        is_pub = int(request.form.get('is_published', 1))
        media_url = request.form.get('media_url', '')
        media_type = request.form.get('media_type', '') or ('photo' if media_url else 'text')
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        execute("UPDATE entries SET title=?,content=?,date=?,year=?,month=?,media_type=?,media_url=?,location=?,tags=?,is_published=?,updated_at=? WHERE id=?",
            (title, content, date_str, dt.year, dt.month, media_type, media_url, location, tags, is_pub, now, entry_id))
        return redirect(url_for('admin'))
    entry = query_one('SELECT * FROM entries WHERE id=?', (entry_id,))
    if not entry:
        abort(404)
    return render_template('admin/edit.html', entry=entry, settings=get_settings())

@app.route('/admin/delete/<int:entry_id>', methods=['POST'])
@login_required
def delete_entry(entry_id):
    execute('DELETE FROM entries WHERE id=?', (entry_id,))
    return redirect(url_for('admin'))

@app.route('/admin/settings', methods=['POST'])
@login_required
def save_settings():
    conn = get_db()
    try:
        for key in ['site_title', 'site_subtitle', 'about_text', 'site_id', 'icp_record', 'police_record']:
            conn.execute('INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)', (key, request.form.get(key, '')))
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for('admin'))

def get_user(username):
    return query_one('SELECT * FROM users WHERE username=?', (username,))

@app.route('/admin/users')
@admin_required
def admin_users():
    users = query_all('SELECT id,username,role,created_at FROM users ORDER BY id')
    return render_template('admin/users.html', users=users, settings=get_settings())

@app.route('/admin/users/new', methods=['GET', 'POST'])
@admin_required
def new_user():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        role = request.form.get('role', 'admin')
        if not username or not password:
            return redirect(url_for('admin_users'))
        pwd_hash = generate_password_hash(password)
        try:
            execute('INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)',
                (username, pwd_hash, role, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        except sqlite3.IntegrityError:
            pass
        return redirect(url_for('admin_users'))
    return redirect(url_for('admin_users'))

@app.route('/admin/users/edit/<int:user_id>', methods=['GET', 'POST'])
@admin_required
def edit_user(user_id):
    user = query_one('SELECT * FROM users WHERE id=?', (user_id,))
    if not user:
        abort(404)
    if request.method == 'POST':
        password = request.form.get('password', '').strip()
        role = request.form.get('role', 'admin')
        if password:
            pwd_hash = generate_password_hash(password)
            execute('UPDATE users SET password_hash=?, role=? WHERE id=?', (pwd_hash, role, user_id))
        else:
            execute('UPDATE users SET role=? WHERE id=?', (role, user_id))
        return redirect(url_for('admin_users'))
    return render_template('admin/edit_user.html', user=user, settings=get_settings())

@app.route('/admin/users/delete/<int:user_id>', methods=['POST'])
@admin_required
def delete_user(user_id):
    # 不允许删除当前登录的自己；不允许删除最后一位 admin（避免无人可管）。
    if user_id == current_user_id():
        return redirect(url_for('admin_users'))
    conn = get_db()
    try:
        admin_count = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin'").fetchone()['c']
        target = conn.execute('SELECT role FROM users WHERE id=?', (user_id,)).fetchone()
        if target and target['role'] == 'admin' and admin_count <= 1:
            return redirect(url_for('admin_users'))
        conn.execute('DELETE FROM users WHERE id=?', (user_id,))
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for('admin_users'))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
