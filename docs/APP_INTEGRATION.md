# Changes needed in the EasyStock app (3 small edits)

The two projects talk **only through the shared database**. Run `sql/agents_schema.sql` first
(see README), then make these edits in the EasyStock app repo.

## 1. Referral link  ->  `app.easystock.co.ke/r/<code>`

`app.py`:

```python
@app.route('/r/<code>')
def referral_landing(code):
    # Just carry the code to the signup form; it is validated when the company is created.
    return redirect(url_for('login', ref=code.lower()[:20]))
```

`login()` in `utils/login.py` passes it to the template (both render_template calls):

```python
return render_template('login.html', shop=None, shop_types=shop_types, error=None,
                       ref=request.args.get('ref', ''))
```

## 2. Optional referral code box on the signup form

In `templates/login.html`, inside the registration modal (`#register-form`), above the submit button:

```html
<div class="form-group row">
    <div class="col-sm-12">
        <input type="text" name="referral_code" id="referral_code"
               class="form-control input-sm" maxlength="20" autocapitalize="none"
               placeholder="Referral code (optional)" value="{{ ref or '' }}">
    </div>
</div>
```

If the visitor arrived through an agent's link, open the modal automatically:

```html
{% if ref %}<script>$(function () { $('#newModal').modal('show'); });</script>{% endif %}
```

In `Login.register()` (`utils/login.py`), right after `company_id = self.db.save_company(...)`:

```python
self.db.attach_referral(company_id, form.get('referral_code', ''))
```

In `utils/db.py` add:

```python
def attach_referral(self, company_id, code):
    """Link a new company to the agent who referred it. A wrong, unknown or inactive
    code is ignored: it must never block someone from signing up."""
    code = (code or '').strip().lower()
    if not code:
        return None
    try:
        return self._execute_write(
            """
            INSERT INTO agent_referrals (agent_id, company_id, referral_code)
            SELECT id, %s, referral_code FROM agents
            WHERE referral_code = %s AND status = 'ACTIVE'
            ON CONFLICT (company_id) DO NOTHING
            RETURNING id
            """,
            (company_id, code))
    except Exception as e:
        print(f"attach_referral error: {e}")
        return None
```

## 3. Record each successful subscription payment

This is what pays the agent. The trigger created by `agents_schema.sql` turns every
row into a commission (KSh 300 first payment, KSh 100 per renewal within 12 months).

`utils/db.py`:

```python
def record_subscription_payment(self, company_id, license_id, package_id, amount, reference):
    return self._execute_write(
        """
        INSERT INTO subscription_payments (company_id, license_id, package_id, amount, reference)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (reference) DO NOTHING
        RETURNING id
        """,
        (company_id, license_id, package_id, amount, reference))
```

`OurPackages.pay()` in `utils/our_packages.py`, in the `status == 'success'` branch:

```python
if status == 'success':
    self.db.update_license(license_id, package_id)
    self.db.record_subscription_payment(
        current_user.company.id, license_id, package_id, amount, reference)
    return True
```

### Security issue found while reading `pay()` (worth fixing now)

`pay()` charges whatever `amount` the browser posts (`request.form['amount']`) and never
checks it against the package. Anyone can POST `amount=1` with `package_id` of a 3-year
package, pay KSh 1 and get the licence. With agents this also means commissions could be
earned on fake low payments. Fix: look the package up server-side and charge `package.pay`:

```python
package = self.db.get_package_by_id(request.form['package_id'])
is_paid = self.pay(request.form['phone'], int(package.pay), request.form['license_id'], package.id)
```

and, after `verify`, check the amount Paystack reports matches (`transaction['data']['amount'] == package.pay * 100`).
