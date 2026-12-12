
from datetime import datetime
import pytz

from flask import render_template, request
from flask_login import current_user

from daily_stock_loader import DailyStockLoader
from utils.entities import Stock
from utils.helper import Helper
from utils.inventory.products_categories import ProductsCategories


class StockTake():

    def __init__(self, db):
        self.db = db

    def fetch(self, stock_date, search, category_id, in_stock=0):
        """
        Fetch stock for a selected date, together with the
        most recent previous stock record for each product.

        Restricts all queries to the current shop.
        Avoids scanning the shop's entire stock history.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        query = """
        WITH previous_date AS (
            SELECT MAX(stock_date) AS stock_date
            FROM stock
            WHERE shop_id = %s
              AND stock_date < %s::date
        ),

        yesterday AS (
            SELECT
                s.product_id,
                COALESCE(NULLIF(s.opening, 'NaN'::float8), 0) AS opening,
                COALESCE(NULLIF(s.additions, 'NaN'::float8), 0) AS additions

            FROM stock s

            INNER JOIN previous_date p
                ON s.stock_date = p.stock_date

            WHERE s.shop_id = %s
        ),

        today AS (
            SELECT
                s.id,
                s.product_id,
                p.name,
                p.category_id,

                COALESCE(NULLIF(s.opening, 'NaN'::float8), 0) AS opening,
                COALESCE(NULLIF(s.additions, 'NaN'::float8), 0) AS additions,

                s.selling_price,
                s.purchase_price

            FROM stock s

            INNER JOIN products p
                ON p.id = s.product_id
               AND p.shop_id = s.shop_id

            WHERE s.shop_id = %s
              AND s.stock_date = %s::date
        )

        SELECT
            t.id,
            t.product_id,
            t.name,
            pc.name,

            COALESCE(y.opening, 0),
            COALESCE(y.additions, 0),

            t.opening,
            t.additions,

            t.selling_price,
            t.purchase_price

        FROM today t

        INNER JOIN product_categories pc
            ON pc.id = t.category_id

        LEFT JOIN yesterday y
            ON y.product_id = t.product_id

        WHERE (t.opening + t.additions) >= %s
        """

        params = [
            shop_id,
            stock_date,
            shop_id,
            shop_id,
            stock_date,
            in_stock
        ]

        if search:
            query += " AND t.name ILIKE %s"
            params.append(f"%{search}%")

        if category_id not in (None, "", 0, "0"):
            try:
                category_id_int = int(category_id)

                if category_id_int > 0:
                    query += " AND t.category_id = %s"
                    params.append(category_id_int)

            except (TypeError, ValueError):
                pass

        query += " ORDER BY t.name, pc.name"

        with self.db.conn.cursor() as cursor:
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()

        return [Stock(*row) for row in rows]

    def get_total(self, report_date):
        """
        Calculate total capital and stock selling value
        for the selected shop and date.
        Handles PostgreSQL floating-point NaN values.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        with self.db.conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COALESCE(
                        SUM(
                            (
                                COALESCE(NULLIF(opening, 'NaN'::float8), 0)
                                +
                                COALESCE(NULLIF(additions, 'NaN'::float8), 0)
                            )
                            *
                            COALESCE(NULLIF(purchase_price, 'NaN'::float8), 0)
                        ),
                        0
                    ) AS capital,

                    COALESCE(
                        SUM(
                            (
                                COALESCE(NULLIF(opening, 'NaN'::float8), 0)
                                +
                                COALESCE(NULLIF(additions, 'NaN'::float8), 0)
                            )
                            *
                            COALESCE(NULLIF(selling_price, 'NaN'::float8), 0)
                        ),
                        0
                    ) AS stock_amount

                FROM stock

                WHERE stock_date = %s::date
                  AND shop_id = %s
                """,
                (report_date, shop_id)
            )

            row = cursor.fetchone()

            return (
                int(row[0] or 0),
                int(row[1] or 0)
            ) if row else (0, 0)

    def update(self, id, opening, additions):
        """
        Update today's stock and carry forward the closing
        balance into the next day's opening stock.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        try:
            with self.db.conn.cursor() as cursor:

                cursor.execute(
                    """
                    UPDATE stock AS t

                    SET opening = %s::float8 + %s::float8,
                        updated_at = CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        updated_by = %s

                    FROM stock AS s

                    WHERE s.id = %s
                      AND s.shop_id = %s

                      AND t.product_id = s.product_id
                      AND t.shop_id = s.shop_id
                      AND t.stock_date = s.stock_date + INTERVAL '1 day'

                      AND t.opening = s.opening + s.additions
                    """,
                    (
                        opening,
                        additions,
                        current_user.id,
                        id,
                        shop_id
                    )
                )

                cursor.execute(
                    """
                    UPDATE stock

                    SET opening = %s,
                        additions = %s,
                        updated_at = CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        updated_by = %s

                    WHERE id = %s
                      AND shop_id = %s
                    """,
                    (
                        opening,
                        additions,
                        current_user.id,
                        id,
                        shop_id
                    )
                )

                self.db.conn.commit()

        except Exception:
            self.db.conn.rollback()
            raise

    def delete(self, product_id):
        """
        Delete today's stock record for the current shop only.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        try:
            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    DELETE FROM stock

                    WHERE product_id = %s
                      AND shop_id = %s
                      AND stock_date = (
                          CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi'
                      )::date
                    """,
                    (product_id, shop_id)
                )

                self.db.conn.commit()

        except Exception:
            self.db.conn.rollback()
            raise

    def add(self, name, purchase_price, selling_price, category_id):
        """
        Create a product or update its existing prices.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        try:
            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO products (
                        name,
                        purchase_price,
                        selling_price,
                        category_id,
                        shop_id,
                        created_at,
                        created_by
                    )

                    VALUES (
                        %s, %s, %s, %s, %s,
                        CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        %s
                    )

                    ON CONFLICT (name, shop_id)

                    DO UPDATE SET
                        purchase_price = EXCLUDED.purchase_price,
                        selling_price = EXCLUDED.selling_price,
                        updated_at = CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        updated_by = EXCLUDED.created_by

                    RETURNING id
                    """,
                    (
                        name.upper(),
                        purchase_price,
                        selling_price,
                        category_id,
                        shop_id,
                        current_user.id
                    )
                )

                product_id = cursor.fetchone()[0]

                self.db.conn.commit()

                return product_id

        except Exception as e:
            self.db.conn.rollback()
            print(f"Error adding product: {e}")
            return None

    def add_stock(self, product_id, purchase_price, selling_price, in_stock):
        """
        Create today's stock record or update an existing one.
        Uses the Nairobi business date.
        """

        self.db.ensure_connection()

        shop_id = current_user.shop.id

        try:
            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO stock (
                        stock_date,
                        product_id,
                        purchase_price,
                        selling_price,
                        opening,
                        additions,
                        shop_id,
                        created_at,
                        created_by
                    )

                    VALUES (
                        (
                            CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi'
                        )::date,
                        %s, %s, %s, %s, 0, %s,
                        CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        %s
                    )

                    ON CONFLICT (stock_date, product_id, shop_id)

                    DO UPDATE SET
                        purchase_price = EXCLUDED.purchase_price,
                        selling_price = EXCLUDED.selling_price,
                        opening = EXCLUDED.opening,
                        updated_at = CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        updated_by = EXCLUDED.created_by

                    RETURNING id
                    """,
                    (
                        product_id,
                        purchase_price,
                        selling_price,
                        in_stock,
                        shop_id,
                        current_user.id
                    )
                )

                stock_id = cursor.fetchone()[0]

                self.db.conn.commit()

                return stock_id

        except Exception as e:
            self.db.conn.rollback()
            print(f"Error adding stock: {e}")
            return None

    def __call__(self):

        nairobi = pytz.timezone("Africa/Nairobi")
        now = datetime.now(nairobi)

        current_date = now.strftime('%Y-%m-%d')

        stock_date = current_date
        search = ''
        category_id = 0

        if request.method == 'POST':

            action = request.form.get('action')

            if action == 'add':

                product_id = self.add(
                    request.form['name'],
                    request.form['purchase_price'],
                    request.form['selling_price'],
                    request.form['category_id_new']
                )

                if product_id:
                    self.add_stock(
                        product_id,
                        request.form['purchase_price'],
                        request.form['selling_price'],
                        request.form['in_stock']
                    )

            elif action == 'update':

                self.update(
                    request.form['id'],
                    request.form['opening'],
                    request.form['additions']
                )

                return 'success'

        elif request.method == 'GET':

            # Ensure this shop has today's stock records,
            # even if the scheduled GHA job has not run yet.
            DailyStockLoader().load(
                current_date,
                current_user.shop.id
            )

            search = request.args.get('search', '')

            try:
                category_id = int(
                    request.args.get('category_id', 0)
                )
            except (TypeError, ValueError):
                category_id = 0

            stock_date = request.args.get(
                'stock_date',
                current_date
            )

        return render_template(
            'stock/stock-take.html',

            helper=Helper(),

            menu='stock',
            sub_menu='stock_take',

            product_categories=ProductsCategories(self.db).fetch(),

            stocks=self.fetch(
                stock_date,
                search,
                category_id
            ),

            page_title='Stock Take',

            stock_date=stock_date,
            current_date=current_date,

            search=search,
            category_id=category_id
        )
