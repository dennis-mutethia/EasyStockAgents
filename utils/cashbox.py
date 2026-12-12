import pytz

from datetime import datetime, timedelta

from flask import render_template, request
from flask_login import current_user

from utils.helper import Helper


class Cash():

    def __init__(
        self,
        date,
        total_sales,
        paid_bills,
        new_bills,
        total_expenses,
        total_points_redeemed,
        cash,
        mpesa,
        cashier_id=None,
        cashier_name=None
    ):
        self.date = date
        self.total_sales = total_sales
        self.paid_bills = paid_bills
        self.new_bills = new_bills
        self.total_expenses = total_expenses
        self.total_points_redeemed = total_points_redeemed
        self.cash = cash
        self.mpesa = mpesa
        self.cashier_id = cashier_id
        self.cashier_name = cashier_name


class CashBox():

    def __init__(self, db):
        self.db = db

    def get_cashiers(self):
        """
        Return (id, name) of users for the current shop,
        used to populate the cashier dropdown.
        """

        self.db.ensure_connection()

        with self.db.conn.cursor() as cursor:

            cursor.execute(
                """
                SELECT id, name
                FROM users
                WHERE shop_id = %s
                ORDER BY name
                """,
                (current_user.shop.id,)
            )

            return cursor.fetchall()

    def fetch(self, report_date):
        """
        Fetch monthly cashbox data for the current shop.

        Restricts stock, expenses, payments, bills,
        redemptions and cashbox queries to the selected month.

        Includes the next day's opening stock to calculate
        the previous day's sales correctly.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        nairobi = pytz.timezone("Africa/Nairobi")

        report_day = datetime.strptime(
            str(report_date),
            "%Y-%m-%d"
        ).date()

        month_start = report_day.replace(day=1)

        next_month = (
            month_start + timedelta(days=32)
        ).replace(day=1)

        today = datetime.now(nairobi).date()

        # Do not include future dates or today's incomplete sales.
        cutoff_date = min(next_month, today)

        # Include one additional stock record as the closing
        # stock boundary for the previous day.
        stock_end_date = min(
            next_month,
            today + timedelta(days=1)
        )

        # Convert Nairobi business-day boundaries to UTC-naive
        # timestamps for created_at columns.
        # This assumes created_at is stored as UTC timestamps.
        start_datetime = datetime.combine(
            month_start,
            datetime.min.time()
        )

        end_datetime = datetime.combine(
            cutoff_date,
            datetime.min.time()
        )

        query = """
            WITH all_stock AS (

                SELECT
                    stock_date,
                    product_id,

                    COALESCE(
                        NULLIF(opening, 'NaN'::float8),
                        0
                    ) AS opening,

                    COALESCE(
                        NULLIF(additions, 'NaN'::float8),
                        0
                    ) AS additions,

                    selling_price

                FROM stock

                WHERE shop_id = %s
                  AND stock_date >= %s
                  AND stock_date <= %s
            ),

            sales AS (

                SELECT
                    today.stock_date,

                    (
                        today.opening
                        + today.additions
                        - tomorrow.opening
                    ) AS sold,

                    today.selling_price

                FROM all_stock today

                LEFT JOIN all_stock tomorrow

                    ON tomorrow.product_id = today.product_id
                   AND tomorrow.stock_date = today.stock_date + 1
            ),

            totals AS (

                SELECT
                    stock_date,
                    SUM(sold * selling_price) AS total_sales

                FROM sales

                WHERE stock_date < %s

                GROUP BY stock_date
            ),

            exp AS (

                SELECT
                    date,
                    SUM(amount) AS total_expenses

                FROM expenses

                WHERE shop_id = %s
                  AND date >= %s
                  AND date < %s

                GROUP BY date
            ),

            points_redeemed AS (

                SELECT
                    DATE(
                        created_at AT TIME ZONE 'Africa/Nairobi'
                    ) AS date,

                    SUM(points_redeemed) AS total_points_redeemed

                FROM redemptions

                WHERE shop_id = %s
                  AND created_at >= %s
                  AND created_at < %s

                GROUP BY 1
            ),

            payments AS (

                SELECT
                    DATE(
                        created_at AT TIME ZONE 'Africa/Nairobi'
                    ) AS date,

                    SUM(amount) AS paid_bills

                FROM payments

                WHERE shop_id = %s
                  AND created_at >= %s
                  AND created_at < %s

                GROUP BY 1
            ),

            bills AS (

                SELECT
                    DATE(
                        created_at AT TIME ZONE 'Africa/Nairobi'
                    ) AS date,

                    SUM(total) AS new_bills

                FROM bills

                WHERE shop_id = %s
                  AND created_at >= %s
                  AND created_at < %s

                GROUP BY 1
            ),

            received AS (

                SELECT
                    date,
                    cash,
                    mpesa,
                    cashier_id

                FROM cashbox

                WHERE shop_id = %s
                  AND date >= %s
                  AND date < %s
            )

            SELECT
                totals.stock_date,

                COALESCE(totals.total_sales, 0),
                COALESCE(payments.paid_bills, 0),
                COALESCE(bills.new_bills, 0),
                COALESCE(exp.total_expenses, 0),
                COALESCE(points_redeemed.total_points_redeemed, 0),
                COALESCE(received.cash, 0),
                COALESCE(received.mpesa, 0),
                received.cashier_id,
                u.name

            FROM totals

            LEFT JOIN exp
                ON exp.date = totals.stock_date

            LEFT JOIN points_redeemed
                ON points_redeemed.date = totals.stock_date

            LEFT JOIN payments
                ON payments.date = totals.stock_date

            LEFT JOIN bills
                ON bills.date = totals.stock_date

            LEFT JOIN received
                ON received.date = totals.stock_date

            LEFT JOIN users u
                ON u.id = received.cashier_id

            ORDER BY totals.stock_date
        """

        params = (
            shop_id,
            month_start,
            stock_end_date,

            cutoff_date,

            shop_id,
            month_start,
            cutoff_date,

            shop_id,
            start_datetime,
            end_datetime,

            shop_id,
            start_datetime,
            end_datetime,

            shop_id,
            start_datetime,
            end_datetime,

            shop_id,
            month_start,
            cutoff_date
        )

        with self.db.conn.cursor() as cursor:

            cursor.execute(query, params)

            rows = cursor.fetchall()

        return [
            Cash(
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                row[6],
                row[7],
                row[8],
                row[9]
            )
            for row in rows
        ]

    def update(self, report_date, cash, mpesa, cashier_id):
        """
        Insert or update the cashbox record for a shop and date.
        """

        self.db.ensure_connection()

        query = """
            INSERT INTO cashbox (
                date,
                cash,
                mpesa,
                shop_id,
                cashier_id,
                created_at,
                created_by
            )

            VALUES (
                %s,
                %s,
                %s,
                %s,
                %s,
                CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                %s
            )

            ON CONFLICT (date, shop_id)

            DO UPDATE SET
                cash = EXCLUDED.cash,
                mpesa = EXCLUDED.mpesa,
                cashier_id = EXCLUDED.cashier_id,

                updated_at = CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                updated_by = %s

            RETURNING id
        """

        params = (
            report_date,
            cash,
            mpesa,
            current_user.shop.id,
            cashier_id,
            current_user.id,
            current_user.id
        )

        try:

            with self.db.conn.cursor() as cursor:

                cursor.execute(query, params)

                result = cursor.fetchone()

                self.db.conn.commit()

                return result[0] if result else None

        except Exception as e:

            self.db.conn.rollback()

            print(f"Error updating cashbox: {e}")

            return None

    def __call__(self):

        nairobi = pytz.timezone("Africa/Nairobi")

        yesterday = datetime.now(nairobi) - timedelta(days=1)

        max_date = yesterday.strftime("%Y-%m-%d")

        report_date = max_date

        if (
            request.method == "POST"
            and request.form.get("action") == "update"
        ):

            report_date = request.form["report_date"]

            cashier_id = request.form.get("cashier_id")
            cashier_id = int(cashier_id) if cashier_id else None

            self.update(
                report_date,
                request.form["cash"],
                request.form["mpesa"],
                cashier_id
            )

        elif request.method == "GET":

            report_date = request.args.get(
                "report_date",
                max_date
            )

        # Cashier filter for the monthly table (kept in the query
        # string, so it also survives the POST from the update modal).
        selected_cashier = request.args.get("cashier_id")
        selected_cashier = (
            int(selected_cashier)
            if selected_cashier and selected_cashier.isdigit()
            else None
        )

        data = self.fetch(report_date)

        # Date-keyed dictionary for O(1) lookup.
        data_by_date = {
            str(c.date): c
            for c in data
        }

        today = data_by_date.get(report_date)

        # The top summary always uses the full data above; only the
        # monthly table is narrowed down by the cashier filter.
        table_data = (
            [c for c in data if c.cashier_id == selected_cashier]
            if selected_cashier
            else data
        )

        total_expected = 0
        total_received = 0
        total_diff = 0

        if today:

            total_expected = (
                today.total_sales
                + today.paid_bills
                - today.new_bills
                - today.total_expenses
                - today.total_points_redeemed
            )

            total_received = (
                today.cash
                + today.mpesa
            )

            total_diff = (
                total_received
                - total_expected
            )

        return render_template(
            "cashbox.html",

            page_title="Cashbox",

            helper=Helper(),

            menu="cashbox",

            data=table_data,

            today=today,

            selected_cashier=selected_cashier,

            cashiers=self.get_cashiers(),

            total_expected=total_expected,

            total_received=total_received,

            total_diff=total_diff,

            report_date=report_date,

            max_date=max_date
        )
