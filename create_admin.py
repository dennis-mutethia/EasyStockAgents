"""Create (or promote) the first admin agent.   python create_admin.py "Your Name" 0712345678 "a-strong-password" """
import sys

from werkzeug.security import generate_password_hash

from utils.agents import Agents
from utils.db import Db
from utils.helper import Helper

if len(sys.argv) != 4:
    sys.exit('Usage: python create_admin.py "Full Name" 07XXXXXXXX "password"')

name, phone, password = sys.argv[1], Helper.normalize_phone(sys.argv[2]), sys.argv[3]
db = Db()
db.ensure_connection()
agents = Agents(db)

existing = db.one("SELECT id FROM agents WHERE phone = %s", (phone,))
if existing:
    db.run("UPDATE agents SET is_admin = TRUE, status = 'ACTIVE', password_hash = %s WHERE id = %s",
           (generate_password_hash(password), existing['id']))
    print(f"Promoted existing agent {phone} to admin.")
else:
    agent, error = agents.register(name, phone, password, status='ACTIVE')
    if error:
        sys.exit(error)
    db.run("UPDATE agents SET is_admin = TRUE WHERE id = %s", (agent.id,))
    print(f"Admin created: {agent.name} ({phone})")
