
import pytz
from datetime import datetime, timedelta

from flask import render_template, request
from flask_login import current_user

from utils.entities import Sale
from utils.helper import Helper
from utils.inventory.products_categories import ProductsCategories


class SalesReport():
    def __init__(self, db):
        self.db = db

    def fetch(self, report_date, category_id=0):
        self.db.ensure_connection()

        shop_id = current_user.shop.id

        # Apply category filtering as early as possible.
        category_filter = ""
        params = [shop_id]

        if category_id > 0:
            category_filter = "AND p.category_id = %s"
            params.append(category_id)

        query = f"""
            WITH products AS (
                SELECT
                    p.id,
                    p.name,
                    p.category_id,
                    pc.name AS category_name
                FROM products p
                LEFT JOIN product_categories pc
                    ON pc.id = p.category_id
                WHERE p.shop_id = %s
                {category_filter}
            ),

            today AS (
                SELECT
                    s.stock_date::date AS report_date,
                    s.product_id,
                    p.name AS item_name,
                    p.category_id,
                    p.category_name,
                    s.selling_price,
                    CASE
                        WHEN s.opening = 'Nan' THEN 0
                        ELSE s.opening
                    END AS opening,
                    CASE
                        WHEN s.additions = 'Nan' THEN 0
                        ELSE s.additions
                    END AS additions
                FROM stock s
                INNER JOIN products p
                    ON p.id = s.product_id
                WHERE s.shop_id = %s
                  AND s.stock_date >= %s::date
                  AND s.stock_date < (%s::date + INTERVAL '1 day')
            ),

            tomorrow AS (
                SELECT
                    product_id,
                    CASE
                        WHEN opening = 'Nan' THEN 0
                        ELSE opening
                    END AS opening
                FROM stock
                WHERE shop_id = %s
                  AND stock_date >= (%s::date + INTERVAL '1 day')
                  AND stock_date < (%s::date + INTERVAL '2 days')
            )

            SELECT
                today.report_date,
                today.item_name,
                today.category_name,
                today.selling_price,
                (
                    today.opening +
                    today.additions -
                    tomorrow.opening
                ) AS sold
            FROM today
            INNER JOIN tomorrow
                ON tomorrow.product_id = today.product_id
            WHERE (
                today.opening +
                today.additions -
                tomorrow.opening
            ) > 0
            ORDER BY sold DESC
        """

        params.extend([
            shop_id,
            report_date,
            report_date,
            shop_id,
            report_date,
            report_date
        ])

        with self.db.conn.cursor() as cursor:
            cursor.execute(query, tuple(params))
            data = cursor.fetchall()

        return [
            Sale(
                row[0],
                row[1],
                row[2],
                row[3],
                row[4]
            )
            for row in data
        ]

    def __call__(self):
        # Resolve Nairobi date once.
        now = datetime.now(pytz.timezone("Africa/Nairobi"))

        yesterday = now - timedelta(days=1)

        report_date = yesterday.strftime('%Y-%m-%d')
        max_date = report_date
        category_id = 0

        if request.method == 'GET':
            report_date = request.args.get(
                'report_date',
                report_date
            )

            try:
                category_id = max(
                    0,
                    int(request.args.get('category_id', 0))
                )
            except (ValueError, TypeError):
                category_id = 0

        # Validate report date.
        try:
            datetime.strptime(report_date, '%Y-%m-%d')
        except (ValueError, TypeError):
            return "Invalid report date", 400

        sales = self.fetch(report_date, category_id)

        # Calculate grand total efficiently.
        grand_total = sum(
            (sale.selling_price or 0) * (sale.sold or 0)
            for sale in sales
        )

        product_categories = ProductsCategories(self.db).fetch()

        return render_template(
            'reports/sales-report.html',
            page_title='Reports > Sales',
            helper=Helper(),
            menu='reports',
            sub_menu='sales_report',
            sales=sales,
            grand_total=grand_total,
            product_categories=product_categories,
            category_id=category_id,
            report_date=report_date,
            max_date=max_date
        )
