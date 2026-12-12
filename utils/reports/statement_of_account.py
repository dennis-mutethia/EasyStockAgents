
import pytz
from datetime import datetime, timedelta
from flask import render_template, request, Response
from flask_login import current_user

from utils.entities import Statement
from utils.helper import Helper


class StatementOfAccount():
    def __init__(self, db):
        self.db = db

    def fetch(self, from_date, to_date):
        self.db.ensure_connection()

        query = """
            WITH all_stock AS (
                SELECT
                    stock_date::date AS stock_date,
                    product_id,
                    CASE WHEN opening = 'Nan' THEN 0 ELSE opening END AS opening,
                    CASE WHEN additions = 'Nan' THEN 0 ELSE additions END AS additions,
                    purchase_price,
                    selling_price
                FROM stock
                WHERE shop_id = %s
                  AND stock_date >= %s::date
                  AND stock_date < (%s::date + INTERVAL '2 days')
            ),

            sales AS (
                SELECT
                    today.stock_date AS date,
                    today.selling_price,
                    (
                        today.opening +
                        today.additions -
                        tomorrow.opening
                    ) AS sold
                FROM all_stock AS today
                INNER JOIN all_stock AS tomorrow
                    ON tomorrow.product_id = today.product_id
                   AND tomorrow.stock_date = today.stock_date + 1
            ),

            totals AS (
                SELECT
                    date,
                    SUM(sold * selling_price) AS total_sales,
                    0 AS total_purchases,
                    0 AS expenses,
                    0 AS paid_debts,
                    0 AS new_debts
                FROM sales
                GROUP BY date
            ),

            purchases AS (
                SELECT
                    stock_date AS date,
                    0 AS total_sales,
                    SUM(additions * purchase_price) AS total_purchases,
                    0 AS expenses,
                    0 AS paid_debts,
                    0 AS new_debts
                FROM all_stock
                GROUP BY stock_date
            ),

            expenses AS (
                SELECT
                    date,
                    0 AS total_sales,
                    0 AS total_purchases,
                    SUM(amount) AS expenses,
                    0 AS paid_debts,
                    0 AS new_debts
                FROM expenses
                WHERE shop_id = %s
                  AND date >= %s::date
                  AND date < (%s::date + INTERVAL '1 day')
                GROUP BY date
            ),

            paid_debts AS (
                SELECT
                    created_at::date AS date,
                    0 AS total_sales,
                    0 AS total_purchases,
                    0 AS expenses,
                    SUM(amount) AS paid_debts,
                    0 AS new_debts
                FROM payments
                WHERE shop_id = %s
                  AND created_at >= %s::date
                  AND created_at < (%s::date + INTERVAL '1 day')
                GROUP BY created_at::date
            ),

            new_debts AS (
                SELECT
                    created_at::date AS date,
                    0 AS total_sales,
                    0 AS total_purchases,
                    0 AS expenses,
                    0 AS paid_debts,
                    SUM(total) AS new_debts
                FROM bills
                WHERE shop_id = %s
                  AND created_at >= %s::date
                  AND created_at < (%s::date + INTERVAL '1 day')
                GROUP BY created_at::date
            ),

            final AS (
                SELECT * FROM totals
                UNION ALL
                SELECT * FROM purchases
                UNION ALL
                SELECT * FROM expenses
                UNION ALL
                SELECT * FROM paid_debts
                UNION ALL
                SELECT * FROM new_debts
            )

            SELECT
                date,
                SUM(total_sales) AS total_sales,
                SUM(total_purchases) AS total_purchases,
                SUM(expenses) AS expenses,
                SUM(paid_debts) AS paid_debts,
                SUM(new_debts) AS new_debts
            FROM final
            WHERE date >= %s::date
              AND date <= %s::date
            GROUP BY date
            ORDER BY date ASC
        """

        shop_id = current_user.shop.id

        params = (
            shop_id, from_date, to_date,   # all_stock
            shop_id, from_date, to_date,   # expenses
            shop_id, from_date, to_date,   # payments
            shop_id, from_date, to_date,   # bills
            from_date, to_date             # final filter
        )

        with self.db.conn.cursor() as cursor:
            cursor.execute(query, params)
            data = cursor.fetchall()

        return [
            Statement(
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5]
            )
            for row in data
        ]

    def _resolve_dates(self):
        """Resolve and validate statement date range using Nairobi time."""

        now = datetime.now(pytz.timezone("Africa/Nairobi"))

        yesterday = now - timedelta(days=1)

        max_date = yesterday.strftime('%Y-%m-%d')

        from_date = now.replace(day=1).strftime('%Y-%m-%d')
        to_date = max_date

        if request.method == 'GET':
            from_date = request.args.get('from_date', from_date)
            to_date = request.args.get('to_date', to_date)

        # Validate date formats
        try:
            start_date = datetime.strptime(from_date, '%Y-%m-%d').date()
            end_date = datetime.strptime(to_date, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            raise ValueError("Invalid date format")

        # Normalize reversed date ranges
        if start_date > end_date:
            start_date, end_date = end_date, start_date

        return (
            start_date.strftime('%Y-%m-%d'),
            end_date.strftime('%Y-%m-%d'),
            max_date
        )

    def __call__(self):
        try:
            from_date, to_date, max_date = self._resolve_dates()
        except ValueError:
            return "Invalid date range", 400

        statements = self.fetch(from_date, to_date)

        return render_template(
            'reports/statement-of-account.html',
            page_title='Reports > Statement of Account',
            helper=Helper(),
            menu='reports',
            sub_menu='statement_of_account',
            statements=statements,
            from_date=from_date,
            to_date=to_date,
            max_date=max_date
        )

    def download_pdf(self):
        """Generate downloadable statement of account PDF."""

        try:
            from_date, to_date, _ = self._resolve_dates()
        except ValueError:
            return "Invalid date range", 400

        statements = self.fetch(from_date, to_date)

        from utils.reports.statement_pdf import build_statement_pdf

        pdf_bytes = build_statement_pdf(
            current_user.shop.name,
            from_date,
            to_date,
            statements
        )

        filename = f"statement-of-account_{from_date}_to_{to_date}.pdf"

        return Response(
            pdf_bytes,
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"'
            }
        )
