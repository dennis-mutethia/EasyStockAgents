
from flask import render_template, request
from flask_login import current_user

from utils.helper import Helper
from utils.entities import Cards
from utils.customers.customers import Customers


class LoyaltyPoints():
    def __init__(self, db):
        self.db = db

    def fetch(self):
        self.db.ensure_connection()

        with self.db.conn.cursor() as cursor:
            cursor.execute(
                """
                WITH points_earned AS (
                    SELECT card_id, SUM(points_earned) AS points
                    FROM points
                    WHERE shop_id = %s
                    GROUP BY card_id
                ),
                points_redeemed AS (
                    SELECT card_id, SUM(points_redeemed) AS points
                    FROM redemptions
                    WHERE shop_id = %s
                    GROUP BY card_id
                )
                SELECT
                    c.id,
                    c.card_no,
                    cu.name,
                    cu.phone,
                    COALESCE(pe.points, 0) -
                    COALESCE(pr.points, 0) AS points
                FROM cards c
                INNER JOIN customers cu
                    ON cu.id = c.customer_id
                    AND cu.shop_id = c.shop_id
                LEFT JOIN points_earned pe
                    ON pe.card_id = c.id
                LEFT JOIN points_redeemed pr
                    ON pr.card_id = c.id
                WHERE c.shop_id = %s
                  AND c.customer_id IS NOT NULL
                ORDER BY c.card_no ASC
                """,
                (
                    current_user.shop.id,
                    current_user.shop.id,
                    current_user.shop.id
                )
            )

            return [Cards(*row) for row in cursor.fetchall()]

    def add(self, customer_id, card_no):
        self.db.ensure_connection()

        customer_id = str(customer_id).strip()
        card_no = str(card_no).strip()

        if not customer_id or not card_no:
            return None, 'Please select a customer and enter a card number.'

        try:
            customer_id = int(customer_id)

            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO cards (
                        customer_id,
                        card_no,
                        shop_id,
                        created_at,
                        created_by
                    )
                    SELECT
                        id,
                        %s,
                        shop_id,
                        CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        %s
                    FROM customers
                    WHERE id = %s
                      AND shop_id = %s
                    RETURNING id
                    """,
                    (
                        card_no,
                        current_user.id,
                        customer_id,
                        current_user.shop.id
                    )
                )

                if not cursor.fetchone():
                    self.db.conn.rollback()
                    return None, 'Selected customer was not found in your shop.'

            self.db.conn.commit()
            return f'Loyalty card {card_no} added successfully.', None

        except Exception as e:
            print(f"LOYALTY ADD CARD ERROR: {repr(e)}", flush=True)
            self.db.conn.rollback()
            return None, 'Card number already exists or this customer already has a card.'

    def add_points(self, card_id, amount_spent):
        self.db.ensure_connection()

        print(
            "LOYALTY ADD POINTS INPUT:",
            repr(card_id),
            repr(amount_spent),
            flush=True
        )

        try:
            card_id = int(card_id)
            amount_spent = float(amount_spent)

            if card_id <= 0:
                return None, 'Please select a valid loyalty card.'

            if amount_spent <= 0:
                return None, 'Amount spent must be greater than zero.'

            # KSh 100 spent earns 1 point.
            points_earned = amount_spent / 100

            with self.db.conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO points (
                        card_id,
                        amount_spent,
                        points_earned,
                        shop_id,
                        created_at,
                        created_by
                    )
                    SELECT
                        id,
                        %s,
                        %s,
                        shop_id,
                        CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        %s
                    FROM cards
                    WHERE id = %s
                      AND shop_id = %s
                      AND customer_id IS NOT NULL
                    RETURNING id
                    """,
                    (
                        amount_spent,
                        points_earned,
                        current_user.id,
                        card_id,
                        current_user.shop.id
                    )
                )

                if not cursor.fetchone():
                    self.db.conn.rollback()
                    return None, 'Loyalty card was not found or is no longer assigned to a customer.'

            self.db.conn.commit()

            return (
                f'Added {points_earned:g} points for an amount spent of {amount_spent:g} successfully.',
                None
            )

        except (ValueError, TypeError) as e:
            print(
                "LOYALTY ADD POINTS VALIDATION ERROR:",
                repr(card_id),
                repr(amount_spent),
                repr(e),
                flush=True
            )
            self.db.conn.rollback()
            return None, 'Please enter a valid card and amount spent.'

        except Exception as e:
            print(f"LOYALTY ADD POINTS ERROR: {repr(e)}", flush=True)
            self.db.conn.rollback()
            return None, 'An error occurred while adding points. Please try again later.'

    def redeem_points(self, card_id, points_redeemed):
        self.db.ensure_connection()

        print(
            "LOYALTY REDEEM POINTS INPUT:",
            repr(card_id),
            repr(points_redeemed),
            flush=True
        )

        try:
            card_id = int(card_id)
            points_redeemed = float(points_redeemed)

            if card_id <= 0:
                return None, 'Please select a valid loyalty card.'

            if points_redeemed <= 0:
                return None, 'Points to redeem must be greater than zero.'

            with self.db.conn.cursor() as cursor:

                # Lock the card to prevent simultaneous redemptions
                # from spending the same points balance.
                cursor.execute(
                    """
                    SELECT id
                    FROM cards
                    WHERE id = %s
                      AND shop_id = %s
                      AND customer_id IS NOT NULL
                    FOR UPDATE
                    """,
                    (card_id, current_user.shop.id)
                )

                card = cursor.fetchone()

                if not card:
                    self.db.conn.rollback()
                    return None, 'Loyalty card was not found.'

                cursor.execute(
                    """
                    SELECT
                        COALESCE(
                            (SELECT SUM(points_earned)
                             FROM points
                             WHERE card_id = %s AND shop_id = %s),
                            0
                        )
                        -
                        COALESCE(
                            (SELECT SUM(points_redeemed)
                             FROM redemptions
                             WHERE card_id = %s AND shop_id = %s),
                            0
                        )
                    """,
                    (
                        card_id,
                        current_user.shop.id,
                        card_id,
                        current_user.shop.id
                    )
                )

                available_points = float(cursor.fetchone()[0])

                if points_redeemed > available_points:
                    self.db.conn.rollback()
                    return (
                        None,
                        f'Insufficient points. Available balance: {available_points:g}.'
                    )

                # 1 point = KSh 1 redemption value.
                amount_redeemed = points_redeemed

                cursor.execute(
                    """
                    INSERT INTO redemptions (
                        card_id,
                        points_redeemed,
                        amount_redeemed,
                        shop_id,
                        created_at,
                        created_by
                    )
                    VALUES (
                        %s, %s, %s, %s,
                        CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Nairobi',
                        %s
                    )
                    """,
                    (
                        card_id,
                        points_redeemed,
                        amount_redeemed,
                        current_user.shop.id,
                        current_user.id
                    )
                )

            self.db.conn.commit()

            return (
                f'Redeemed {points_redeemed:g} points for KSh {amount_redeemed:g} successfully.',
                None
            )

        except (ValueError, TypeError) as e:
            print(
                "LOYALTY REDEEM POINTS VALIDATION ERROR:",
                repr(card_id),
                repr(points_redeemed),
                repr(e),
                flush=True
            )
            self.db.conn.rollback()
            return None, 'Please enter a valid card and number of points.'

        except Exception as e:
            print(f"LOYALTY REDEEM POINTS ERROR: {repr(e)}", flush=True)
            self.db.conn.rollback()
            return None, 'An error occurred while redeeming points. Please try again later.'

    def __call__(self):
        success = None
        errors = None

        if request.method == 'POST':
            action = request.form.get('action')

            if action == 'add':
                success, errors = self.add(
                    request.form.get('customer_id'),
                    request.form.get('card_no')
                )

            elif action == 'add_points':
                success, errors = self.add_points(
                    request.form.get('card_id'),
                    request.form.get('amount_spent')
                )

            elif action == 'redeem_points':
                success, errors = self.redeem_points(
                    request.form.get('card_id'),
                    request.form.get('points_redeemed')
                )

        return render_template(
            'customers/loyalty-points.html',
            helper=Helper(),
            cards=self.fetch(),
            customers=Customers(self.db).fetch(),
            menu='customers',
            sub_menu='loyalty_points',
            page_title='Loyalty Points',
            success=success,
            errors=errors
        )
