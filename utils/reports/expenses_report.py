import pytz
from datetime import datetime
from flask import render_template, request

from utils.expenses import Expenses
from utils.helper import Helper

class ExpensesReport():
    def __init__(self, db): 
        self.db = db

         
    def __call__(self):
        current_date = datetime.now(pytz.timezone("Africa/Nairobi")).strftime('%Y-%m-%d')
        from_date = datetime.now(pytz.timezone("Africa/Nairobi")).replace(day=1).strftime('%Y-%m-%d')
        to_date = current_date
        
        if request.method == 'GET':   
            try:    
                from_date = request.args.get('from_date', from_date)
                to_date = request.args.get('to_date', to_date)
            except Exception as e:
                print(f"An error occurred: {e}")               
        
        expenses = Expenses(self.db).fetch(from_date, to_date) 
                  
        return render_template(
            'reports/expenses-report.html',
            page_title='Reports > Expenses',
            helper=Helper(), menu='reports',
            sub_menu='expenses_report',
            expenses=expenses, 
            from_date=from_date, 
            to_date=to_date, 
            current_date=current_date                               
        )