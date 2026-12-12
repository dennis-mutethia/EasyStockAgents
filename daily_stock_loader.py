
from datetime import datetime

import pytz

from utils.db import Db


class DailyStockLoader:
    def __init__(self):
        self.db = Db()

    def load(self, stock_date, shop_id=None):
        """
        Create missing stock records for a given date.

        If shop_id is supplied, only that shop is processed.
        If shop_id is None, all shops are processed.

        Opening stock is carried forward from the latest available
        stock record before stock_date.
        Existing records are never overwritten.
        """
        self.db.create_current_month_partition()
        self.db.ensure_connection()

        query = """
            WITH products AS (
                SELECT
                    id,
                    shop_id,
                    purchase_price,
                    selling_price
                FROM products
                {product_filter}
            )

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

            SELECT
                %s::date,
                p.id,

                COALESCE(
                    NULLIF(latest.purchase_price, 'NaN'::float8),
                    p.purchase_price
                ),

                COALESCE(
                    NULLIF(latest.selling_price, 'NaN'::float8),
                    p.selling_price
                ),

                COALESCE(
                    NULLIF(latest.opening, 'NaN'::float8),
                    0
                ) +
                COALESCE(
                    NULLIF(latest.additions, 'NaN'::float8),
                    0
                ),

                0,
                p.shop_id,
                CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                0

            FROM products p

            LEFT JOIN LATERAL (
                SELECT
                    s.purchase_price,
                    s.selling_price,
                    s.opening,
                    s.additions
                FROM stock s
                WHERE
                    s.product_id = p.id
                    AND s.shop_id = p.shop_id
                    AND s.stock_date < %s::date
                ORDER BY s.stock_date DESC
                LIMIT 1
            ) latest ON TRUE

            WHERE NOT EXISTS (
                SELECT 1
                FROM stock existing
                WHERE
                    existing.stock_date = %s::date
                    AND existing.product_id = p.id
                    AND existing.shop_id = p.shop_id
            )

            ON CONFLICT (stock_date, product_id, shop_id)
            DO NOTHING
        """

        product_filter = ""
        params = []

        if shop_id is not None:
            product_filter = "WHERE shop_id = %s"
            params.append(shop_id)

        query = query.format(product_filter=product_filter)

        # Placeholder order follows the SQL statement.
        params.extend([
            stock_date,
            stock_date,
            stock_date
        ])

        try:
            with self.db.conn.cursor() as cursor:
                cursor.execute(query, tuple(params))
                inserted = cursor.rowcount

            self.db.conn.commit()
            return inserted

        except Exception:
            self.db.conn.rollback()
            raise

    def __call__(self):
        """
        Global daily loader used by GitHub Actions.
        """
        current_date = datetime.now(
            pytz.timezone("Africa/Nairobi")
        ).strftime("%Y-%m-%d")

        return self.load(current_date)


if __name__ == "__main__":
    DailyStockLoader()()
