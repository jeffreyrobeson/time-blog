#!/usr/bin/env python3
"""创建首位 admin 账号。

用途：从空库首次部署时，init_db() 建好 users 表后用本脚本初始化第一个 admin。
若 users 表里已有用户，本脚本会拒绝运行（避免误建第二个 admin）。

用法：
    ./venv/bin/python3 init_admin.py <用户名> <密码>
或交互式：
    ./venv/bin/python3 init_admin.py          # 会提示输入用户名和密码
"""
import getpass
import sys
import sqlite3
from werkzeug.security import generate_password_hash

DB_PATH = 'blog.db'

def main():
    if len(sys.argv) >= 3:
        username, password = sys.argv[1], sys.argv[2]
    else:
        try:
            username = input('用户名: ').strip()
            password = getpass.getpass('密码: ')
        except (EOFError, KeyboardInterrupt):
            print('\n✗ 已取消'); sys.exit(1)
    if not username or not password:
        print('✗ 用户名和密码都不能为空'); sys.exit(1)

    conn = sqlite3.connect(DB_PATH)
    try:
        exists = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        if exists:
            print(f'✗ users 表里已有 {exists} 个用户,本脚本仅用于空库初始化首位 admin。')
            print('  要新增用户请登录后台 /admin/users 操作。')
            sys.exit(1)
        try:
            conn.execute(
                'INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,datetime("now"))',
                (username, generate_password_hash(password), 'admin'))
            conn.commit()
        except sqlite3.IntegrityError:
            print(f'✗ 用户名 {username!r} 已存在'); sys.exit(1)
        print(f'✓ admin 用户 {username!r} 已创建,可用它登录 /login')
    finally:
        conn.close()

if __name__ == '__main__':
    main()
