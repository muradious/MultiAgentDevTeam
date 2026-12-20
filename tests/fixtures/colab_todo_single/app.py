import os
import sqlite3
from flask import Flask, request, jsonify, send_from_directory

app = Flask(__name__)

def get_db_connection():
    conn = sqlite3.connect(os.environ["DB_PATH"])
    conn.row_factory = sqlite3.Row
    return conn

@app.route('/')
def index():
    return send_from_directory('static', 'index.html')

@app.route('/api/todos', methods=['GET'])
def get_todos():
    conn = get_db_connection()
    todos = conn.execute('SELECT * FROM todos ORDER BY id ASC').fetchall()
    conn.close()
    return jsonify([dict(todo) for todo in todos])

@app.route('/api/todos', methods=['POST'])
def create_todo():
    data = request.get_json()
    if not data or 'title' not in data or not isinstance(data['title'], str) or not data['title'].strip():
        return jsonify({"error": "Invalid title"}), 400
    title = data['title'].strip()
    conn = get_db_connection()
    conn.execute('INSERT INTO todos (title) VALUES (?)', (title,))
    conn.commit()
    todo_id = conn.lastrowid
    conn.close()
    return jsonify({"id": todo_id, "title": title, "done": False}), 201

@app.route('/api/todos/<int:todo_id>', methods=['PATCH'])
def update_todo(todo_id):
    data = request.get_json()
    if not data or 'done' not in data or not isinstance(data['done'], bool):
        return jsonify({"error": "Invalid done value"}), 400
    done = data['done']
    conn = get_db_connection()
    todo = conn.execute('SELECT * FROM todos WHERE id = ?', (todo_id,)).fetchone()
    if not todo:
        conn.close()
        return jsonify({"error": "Todo not found"}), 404
    conn.execute('UPDATE todos SET done = ? WHERE id = ?', (done, todo_id))
    conn.commit()
    conn.close()
    return jsonify({"id": todo_id, "title": todo['title'], "done": done})

@app.route('/api/todos/<int:todo_id>', methods=['DELETE'])
def delete_todo(todo_id):
    conn = get_db_connection()
    todo = conn.execute('SELECT * FROM todos WHERE id = ?', (todo_id,)).fetchone()
    if not todo:
        conn.close()
        return jsonify({"error": "Todo not found"}), 404
    conn.execute('DELETE FROM todos WHERE id = ?', (todo_id,))
    conn.commit()
    conn.close()
    return '', 204

if __name__ == '__main__':
    app.run(debug=True)
