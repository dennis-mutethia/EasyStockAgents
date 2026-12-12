import pytz
from datetime import datetime
from flask import render_template, request
from flask_login import current_user

from utils.entities import ExpenseReport
from utils.helper import Helper


class Expenses():
    def __init__(self, db): 
        self.db = db
          
    
    def fetch(self, from_date, to_date):
        self.db.ensure_connection()

        with self.db.conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    e.id,
                    e.date,
                    e.name,
                    e.amount,
                    u.id AS user_id,
                    u.name AS user_name

                FROM expenses e

                LEFT JOIN users u
                    ON u.id = e.created_by

                WHERE
                    e.shop_id = %s
                    AND e.date >= %s::date
                    AND e.date < %s::date + INTERVAL '1 day'

                ORDER BY e.date DESC
                """,
                (current_user.shop.id, from_date, to_date)
            )

            rows = cursor.fetchall()

        return [
            ExpenseReport(
                row[0],  # id
                row[1],  # date
                row[2],  # name
                row[3],  # amount
                row[4],  # user_id
                row[5]   # user_name
            )
            for row in rows
        ]  
        
           
    def get_total(self, report_date):
        self.db.ensure_connection()
        with self.db.conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT COALESCE(SUM(amount), 0)
                FROM expenses
                WHERE shop_id = %s AND date = %s::date
                """,
                (current_user.shop.id, report_date)
            )
            return cursor.fetchone()[0]
        
    def add(self, expense_date, name, amount):
        self.db.ensure_connection()
        try:
            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO expenses(date, name, amount, shop_id, created_at, created_by)
                    VALUES(DATE(%s), %s, %s, %s, CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi', %s)
                    RETURNING id
                    """,
                    (expense_date, name.upper(), amount, current_user.shop.id, current_user.id)
                )
                self.db.conn.commit()
                return cursor.fetchone()[0]
        except Exception as e:
            self.db.conn.rollback()
            print(f"Error inserting expense: {e}")
            raise 
            
    def delete(self, id):
        self.db.ensure_connection()

        try:
            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    DELETE FROM expenses
                    WHERE id = %s AND shop_id = %s
                    """,
                    (id, current_user.shop.id)
                )

                self.db.conn.commit()

        except Exception as e:
            self.db.conn.rollback()
            print(f"Error deleting expense: {e}")
            raise
        
    def __call__(self):
        nairobi = pytz.timezone("Africa/Nairobi")
        now = datetime.now(nairobi)
        current_date = now.strftime('%Y-%m-%d')
        from_date = now.replace(day=1).strftime('%Y-%m-%d')
        to_date = current_date

        if request.method == 'POST':
            action = request.form['action']
            if action == 'add':
                self.add(
                    request.form['expense_date'],
                    request.form['name'],
                    request.form['amount']
                )
            elif action == 'delete':
                self.delete(request.form['expense_id'])

        elif request.method == 'GET':
            from_date = request.args.get('from_date', from_date)
            to_date   = request.args.get('to_date', to_date)

        return render_template(
            'expenses.html',
            page_title='Expenses > [Do not include Purchases]',
            helper=Helper(),
            menu='expenses',
            expenses=self.fetch(from_date, to_date),
            from_date=from_date,
            to_date=to_date,
            current_date=current_date
        )