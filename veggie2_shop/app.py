"""Backend server for 'ผักสดส่งตรงจากสวน' (veggie2_shop) using Flask and JSON storage."""

from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "stock.json"
DATA_LOCK = threading.Lock()

app = Flask(__name__)
app.secret_key = os.environ.get("VEGGIE_SECRET_KEY") or secrets.token_hex(32)


DEFAULT_FARMS = [
    {
        "id": 1,
        "farm_name": "สวนลุงสมชาย (เชียงใหม่)",
        "veggie_name": "ผักกาดขาว",
        "price": 25,
        "stock": 50,
    },
    {
        "id": 2,
        "farm_name": "ไร่ป้าศรี (นครปฐม)",
        "veggie_name": "คะน้าฮ่องกง",
        "price": 30,
        "stock": 40,
    },
    {
        "id": 3,
        "farm_name": "ฟาร์มออร์แกนิก (ราชบุรี)",
        "veggie_name": "ผักสลัดกรีนโอ๊ค",
        "price": 45,
        "stock": 30,
    },
    {
        "id": 4,
        "farm_name": "สวนเกษตรพอเพียง (เพชรบูรณ์)",
        "veggie_name": "กะหล่ำปลี",
        "price": 20,
        "stock": 60,
    },
    {
        "id": 5,
        "farm_name": "วิสาหกิจชุมชน (สิงห์บุรี)",
        "veggie_name": "ผักบุ้งจีน",
        "price": 15,
        "stock": 80,
    },
]


def _default_staff_accounts() -> list[dict[str, str]]:
    """Return initial staff and owner accounts with hashed passwords."""
    return [
        {
            "username": "staff",
            "name": "พนักงานประจำสวน",
            "role": "พนักงาน",
            "password_hash": generate_password_hash("staff1234"),
        },
        {
            "username": "admin",
            "name": "เจ้าของร้าน",
            "role": "เจ้าของร้าน",
            "password_hash": generate_password_hash("admin1234"),
        },
    ]


def _ensure_schema(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Ensure all expected top-level keys exist in the JSON database."""
    changed = False
    if not isinstance(data.get("farms"), list):
        data["farms"] = list(DEFAULT_FARMS)
        changed = True
    for key in ("members", "orders", "harvest_logs"):
        if not isinstance(data.get(key), list):
            data[key] = []
            changed = True
    if not isinstance(data.get("staff_accounts"), list) or not data["staff_accounts"]:
        data["staff_accounts"] = _default_staff_accounts()
        changed = True
    return data, changed


def load_data() -> dict[str, Any]:
    """Read and validate the JSON database safely."""
    with DATA_LOCK:
        if not DATA_FILE.exists():
            data, _ = _ensure_schema({})
            _write_data_unlocked(data)
            return data
        with DATA_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        data, changed = _ensure_schema(data)
        if changed:
            _write_data_unlocked(data)
        return data


def _write_data_unlocked(data: dict[str, Any]) -> None:
    """Persist JSON database atomically while DATA_LOCK is held."""
    tmp_path = DATA_FILE.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    tmp_path.replace(DATA_FILE)


def save_data(data: dict[str, Any]) -> None:
    """Persist the JSON database under lock."""
    with DATA_LOCK:
        _write_data_unlocked(data)


def now_str() -> str:
    """Return a readable local timestamp string."""
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


def get_total_sales(data: dict[str, Any]) -> float:
    """Compute cumulative store revenue from all recorded orders."""
    return round(sum(float(order.get("total_amount", 0)) for order in data["orders"]), 2)


def find_farm(data: dict[str, Any], farm_id: int) -> dict[str, Any] | None:
    """Find a farm record by its integer ID."""
    return next((f for f in data["farms"] if int(f["id"]) == farm_id), None)


def find_member_by_phone(data: dict[str, Any], phone: str) -> dict[str, Any] | None:
    """Find a registered customer by normalized phone number."""
    cleaned = phone.strip()
    return next((m for m in data["members"] if m.get("phone") == cleaned), None)


def get_current_customer(data: dict[str, Any]) -> dict[str, Any] | None:
    """Return the logged-in customer profile if present in session."""
    member_id = session.get("customer_id")
    if member_id is None:
        return None
    return next((m for m in data["members"] if m.get("id") == member_id), None)


def staff_required(view_func):
    """Require back-office staff or owner authentication."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("staff_user"):
            flash("กรุณาเข้าสู่ระบบหลังบ้านสำหรับพนักงานหรือเจ้าของร้านก่อน", "warning")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)
    return wrapped


def customer_required(view_func):
    """Require an authenticated customer member before managing personal listings."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        data = load_data()
        customer = get_current_customer(data)
        if not customer:
            session.pop("customer_id", None)
            flash("เฉพาะสมาชิกที่เข้าสู่ระบบเท่านั้นจึงจะสามารถวางขายสินค้าของตนเองได้", "warning")
            return redirect(url_for("customer_login"))
        return view_func(*args, **kwargs)
    return wrapped


def _parse_farm_form() -> tuple[str, str, int | float, int] | None:
    """Validate farm/product form fields and return normalized values or None on error."""
    farm_name = request.form.get("farm_name", "").strip()
    veggie_name = request.form.get("veggie_name", "").strip()
    try:
        price = float(request.form.get("price", 0))
        stock = int(request.form.get("stock", 0))
    except (TypeError, ValueError):
        flash("ราคาและจำนวนสต๊อกต้องเป็นตัวเลขที่ถูกต้อง", "warning")
        return None

    if not farm_name or not veggie_name or price <= 0 or stock < 0:
        flash("กรุณากรอกชื่อสวน/แหล่งปลูก ชื่อผัก ราคา (>0) และสต๊อก (>=0) ให้ถูกต้อง", "warning")
        return None

    clean_price: int | float = int(price) if price.is_integer() else round(price, 2)
    return farm_name, veggie_name, clean_price, stock


@app.template_filter("fmt_num")
def fmt_num(value: Any) -> str:
    """Format numbers without trailing .0 when whole."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if num.is_integer():
        return f"{int(num):,}"
    return f"{num:,.2f}"


@app.route("/")
def index():
    """Render storefront: 5+ farms, cart, shipping details, order history, and total sales."""
    data = load_data()
    customer = get_current_customer(data)
    cart: dict[str, int] = session.get("cart", {})

    cart_items = []
    cart_total = 0.0
    for farm_id_str, qty in cart.items():
        try:
            farm_id = int(farm_id_str)
            qty_int = int(qty)
        except (TypeError, ValueError):
            continue
        farm = find_farm(data, farm_id)
        if not farm or qty_int <= 0:
            continue
        subtotal = round(float(farm["price"]) * qty_int, 2)
        cart_total += subtotal
        cart_items.append({
            "farm_id": farm_id,
            "farm_name": farm["farm_name"],
            "veggie_name": farm["veggie_name"],
            "price": farm["price"],
            "stock": farm["stock"],
            "qty": qty_int,
            "subtotal": subtotal,
        })

    if customer:
        customer_orders = [
            o for o in reversed(data["orders"])
            if o.get("member_id") == customer["id"]
        ]
    else:
        guest_ids = set(session.get("guest_order_ids", []))
        customer_orders = [
            o for o in reversed(data["orders"])
            if o.get("order_id") in guest_ids
        ]

    return render_template(
        "index.html",
        farms=data["farms"],
        total_sales=get_total_sales(data),
        cart_items=cart_items,
        cart_total=round(cart_total, 2),
        customer=customer,
        orders=customer_orders[:10],
        staff_user=session.get("staff_user"),
    )


@app.route("/cart/add", methods=["POST"])
def add_to_cart():
    """Validate requested kg against available stock and add item to session cart."""
    data = load_data()
    try:
        farm_id = int(request.form.get("farm_id", 0))
        qty = int(request.form.get("qty", 0))
    except (TypeError, ValueError):
        flash("กรุณาระบุจำนวนกิโลกรัมเป็นตัวเลขจำนวนเต็มที่ถูกต้อง", "warning")
        return redirect(url_for("index"))

    farm = find_farm(data, farm_id)
    if not farm:
        flash("ไม่พบข้อมูลสวนเกษตรกรที่เลือก", "danger")
        return redirect(url_for("index"))

    if qty <= 0:
        flash("จำนวนที่สั่งซื้อต้องมากกว่า 0 กิโลกรัม", "warning")
        return redirect(url_for("index"))

    available_stock = int(farm["stock"])
    if available_stock <= 0:
        flash(f"สินค้าหมด: {farm['veggie_name']} ({farm['farm_name']}) ไม่มีสต๊อกคงเหลือ", "danger")
        return redirect(url_for("index"))

    cart: dict[str, int] = dict(session.get("cart", {}))
    current_in_cart = int(cart.get(str(farm_id), 0))
    new_qty = current_in_cart + qty

    if new_qty > available_stock:
        flash(
            f"แจ้งเตือน: สั่งซื้อ {farm['veggie_name']} เกินสต๊อกที่มีอยู่! "
            f"(สต๊อกคงเหลือ {available_stock} กก., ในตะกร้ามีแล้ว {current_in_cart} กก.)",
            "warning",
        )
        return redirect(url_for("index"))

    cart[str(farm_id)] = new_qty
    session["cart"] = cart
    flash(
        f"เพิ่ม {farm['veggie_name']} จาก {farm['farm_name']} จำนวน {qty} กก. ลงตะกร้าแล้ว",
        "success",
    )
    return redirect(url_for("index"))


@app.route("/cart/update/<int:farm_id>", methods=["POST"])
def update_cart(farm_id: int):
    """Update or remove an item quantity in the session cart."""
    data = load_data()
    cart: dict[str, int] = dict(session.get("cart", {}))
    action = request.form.get("action", "update")

    if action == "remove":
        cart.pop(str(farm_id), None)
        session["cart"] = cart
        flash("นำรายการออกจากตะกร้าแล้ว", "info")
        return redirect(url_for("index"))

    try:
        qty = int(request.form.get("qty", 0))
    except (TypeError, ValueError):
        flash("กรุณาระบุจำนวนกิโลกรัมให้ถูกต้อง", "warning")
        return redirect(url_for("index"))

    farm = find_farm(data, farm_id)
    if not farm:
        cart.pop(str(farm_id), None)
        session["cart"] = cart
        return redirect(url_for("index"))

    if qty <= 0:
        cart.pop(str(farm_id), None)
        session["cart"] = cart
        flash("นำรายการออกจากตะกร้าแล้ว", "info")
        return redirect(url_for("index"))

    if qty > int(farm["stock"]):
        flash(
            f"แจ้งเตือน: ไม่สามารถสั่งซื้อ {farm['veggie_name']} เกินสต๊อกคงเหลือ ({farm['stock']} กก.) ได้",
            "warning",
        )
        return redirect(url_for("index"))

    cart[str(farm_id)] = qty
    session["cart"] = cart
    flash(f"อัปเดตจำนวน {farm['veggie_name']} เป็น {qty} กก. แล้ว", "success")
    return redirect(url_for("index"))


@app.route("/cart/clear", methods=["POST"])
def clear_cart():
    """Clear all items from the session cart."""
    session["cart"] = {}
    flash("ล้างตะกร้าสินค้าเรียบร้อยแล้ว", "info")
    return redirect(url_for("index"))


@app.route("/checkout", methods=["POST"])
def checkout():
    """Verify stock atomically, deduct inventory, save order, and redirect to receipt."""
    cart: dict[str, int] = session.get("cart", {})
    if not cart:
        flash("ตะกร้าสินค้ายังว่างอยู่ กรุณาเลือกผักที่ต้องการสั่งซื้อก่อน", "warning")
        return redirect(url_for("index"))

    customer_name = request.form.get("customer_name", "").strip()
    customer_phone = request.form.get("customer_phone", "").strip()
    shipping_address = request.form.get("shipping_address", "").strip()

    if not customer_name or not customer_phone or not shipping_address:
        flash("กรุณากรอกชื่อผู้รับ เบอร์โทร และที่อยู่จัดส่งให้ครบถ้วน", "warning")
        return redirect(url_for("index"))

    with DATA_LOCK:
        if not DATA_FILE.exists():
            data, _ = _ensure_schema({})
        else:
            with DATA_FILE.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            data, _ = _ensure_schema(data)

        order_items = []
        total_amount = 0.0

        # Validate every item in the cart against live stock before deducting anything.
        for farm_id_str, qty in cart.items():
            try:
                farm_id = int(farm_id_str)
                qty_int = int(qty)
            except (TypeError, ValueError):
                flash("พบข้อมูลจำนวนสินค้าไม่ถูกต้องในตะกร้า", "warning")
                return redirect(url_for("index"))

            farm = find_farm(data, farm_id)
            if not farm:
                flash("พบสินค้าที่ถูกลบออกจากระบบ กรุณาตรวจสอบตะกร้าใหม่", "warning")
                return redirect(url_for("index"))

            if qty_int <= 0:
                continue

            if qty_int > int(farm["stock"]):
                flash(
                    f"แจ้งเตือน: {farm['veggie_name']} ({farm['farm_name']}) "
                    f"มีสต๊อกคงเหลือเพียง {farm['stock']} กก. ไม่สามารถสั่งซื้อ {qty_int} กก. ได้",
                    "warning",
                )
                return redirect(url_for("index"))

            subtotal = round(float(farm["price"]) * qty_int, 2)
            total_amount += subtotal
            order_items.append({
                "farm_id": farm_id,
                "farm_name": farm["farm_name"],
                "veggie_name": farm["veggie_name"],
                "price": farm["price"],
                "qty": qty_int,
                "subtotal": subtotal,
                "owner_member_id": farm.get("owner_member_id"),
                "owner_name": farm.get("owner_name"),
            })

        if not order_items:
            flash("ไม่มีรายการสั่งซื้อที่สมบูรณ์ในตะกร้า", "warning")
            return redirect(url_for("index"))

        # Deduct stock immediately after full validation.
        for item in order_items:
            farm = find_farm(data, item["farm_id"])
            if farm is not None:
                farm["stock"] = int(farm["stock"]) - int(item["qty"])

        next_order_num = len(data["orders"]) + 1
        order_id = f"INV-{datetime.now().strftime('%Y%m%d')}-{next_order_num:04d}"
        new_order = {
            "order_id": order_id,
            "created_at": now_str(),
            "member_id": session.get("customer_id"),
            "customer_name": customer_name,
            "customer_phone": customer_phone,
            "shipping_address": shipping_address,
            "items": order_items,
            "total_amount": round(total_amount, 2),
        }
        data["orders"].append(new_order)
        _write_data_unlocked(data)

    session["cart"] = {}
    if not session.get("customer_id"):
        guest_ids = list(session.get("guest_order_ids", []))
        guest_ids.append(order_id)
        session["guest_order_ids"] = guest_ids

    flash(f"สั่งซื้อสำเร็จ! ออกใบเสร็จเลขที่ {order_id} และตัดสต๊อกเรียบร้อยแล้ว", "success")
    return redirect(url_for("receipt", order_id=order_id))


@app.route("/receipt/<order_id>")
def receipt(order_id: str):
    """Display printable receipt for a completed order."""
    data = load_data()
    order = next((o for o in data["orders"] if o.get("order_id") == order_id), None)
    if not order:
        flash("ไม่พบเลขที่ใบเสร็จที่ต้องการ", "danger")
        return redirect(url_for("index"))
    return render_template("receipt.html", order=order)


@app.route("/manual")
def manual():
    """Render comprehensive application manual, Data Dictionary, DFD, ER-Diagram, and Flowcharts."""
    data = load_data()
    return render_template(
        "manual.html",
        customer=get_current_customer(data),
        staff_user=session.get("staff_user"),
        farm_count=len(data["farms"]),
        member_count=len(data["members"]),
        order_count=len(data["orders"]),
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    """Register a new customer member (name, phone, address, password)."""
    if request.method == "GET":
        return render_template("register.html")

    name = request.form.get("name", "").strip()
    phone = request.form.get("phone", "").strip()
    address = request.form.get("address", "").strip()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not name or not phone or not address or not password:
        flash("กรุณากรอกข้อมูลให้ครบทุกช่อง", "warning")
        return render_template("register.html", form=request.form)

    if len(password) < 4:
        flash("รหัสผ่านต้องมีความยาวอย่างน้อย 4 ตัวอักษร", "warning")
        return render_template("register.html", form=request.form)

    if password != confirm_password:
        flash("รหัสผ่านและการยืนยันรหัสผ่านไม่ตรงกัน", "warning")
        return render_template("register.html", form=request.form)

    data = load_data()
    if find_member_by_phone(data, phone):
        flash("เบอร์โทรศัพท์นี้ถูกสมัครสมาชิกไว้แล้ว กรุณาเข้าสู่ระบบ", "warning")
        return render_template("register.html", form=request.form)

    next_id = max((int(m.get("id", 0)) for m in data["members"]), default=0) + 1
    new_member = {
        "id": next_id,
        "name": name,
        "phone": phone,
        "address": address,
        "password_hash": generate_password_hash(password),
        "created_at": now_str(),
    }
    data["members"].append(new_member)
    save_data(data)

    session["customer_id"] = next_id
    flash(f"สมัครสมาชิกสำเร็จ! ยินดีต้อนรับคุณ {name}", "success")
    return redirect(url_for("index"))


@app.route("/customer/login", methods=["GET", "POST"])
def customer_login():
    """Authenticate an existing customer by phone number and password."""
    if request.method == "GET":
        return render_template("customer_login.html")

    phone = request.form.get("phone", "").strip()
    password = request.form.get("password", "")

    data = load_data()
    member = find_member_by_phone(data, phone)
    if not member or not check_password_hash(member.get("password_hash", ""), password):
        flash("เบอร์โทรศัพท์หรือรหัสผ่านไม่ถูกต้อง", "danger")
        return render_template("customer_login.html", phone=phone)

    session["customer_id"] = member["id"]
    flash(f"เข้าสู่ระบบสำเร็จ ยินดีต้อนรับคุณ {member['name']}", "success")
    return redirect(url_for("index"))


@app.route("/customer/logout")
def customer_logout():
    """Log out the current customer."""
    session.pop("customer_id", None)
    flash("ออกจากระบบสมาชิกเรียบร้อยแล้ว", "info")
    return redirect(url_for("index"))


@app.route("/member/products")
@customer_required
def member_products():
    """Render the member's own product-selling dashboard."""
    data = load_data()
    customer = get_current_customer(data)
    assert customer is not None
    member_id = customer["id"]

    my_farms = [f for f in data["farms"] if f.get("owner_member_id") == member_id]
    my_orders = []
    my_sales = 0.0
    for order in reversed(data["orders"]):
        matched_items = [
            item for item in order.get("items", [])
            if item.get("owner_member_id") == member_id
        ]
        if matched_items:
            order_subtotal = round(sum(float(item.get("subtotal", 0)) for item in matched_items), 2)
            my_sales += order_subtotal
            my_orders.append({
                "order_id": order["order_id"],
                "created_at": order["created_at"],
                "customer_name": order["customer_name"],
                "customer_phone": order["customer_phone"],
                "shipping_address": order["shipping_address"],
                "items": matched_items,
                "member_subtotal": order_subtotal,
            })

    return render_template(
        "member_products.html",
        customer=customer,
        my_farms=my_farms,
        my_orders=my_orders,
        my_sales=round(my_sales, 2),
        total_my_stock=sum(int(f["stock"]) for f in my_farms),
    )


@app.route("/member/products/add", methods=["POST"])
@customer_required
def member_add_product():
    """Allow a logged-in member to publish their own vegetable listing for sale."""
    parsed = _parse_farm_form()
    if not parsed:
        return redirect(url_for("member_products"))
    farm_name, veggie_name, clean_price, stock = parsed

    data = load_data()
    customer = get_current_customer(data)
    assert customer is not None

    next_id = max((int(f["id"]) for f in data["farms"]), default=0) + 1
    data["farms"].append({
        "id": next_id,
        "farm_name": farm_name,
        "veggie_name": veggie_name,
        "price": clean_price,
        "stock": stock,
        "owner_member_id": customer["id"],
        "owner_name": customer["name"],
    })
    data["harvest_logs"].append({
        "logged_at": now_str(),
        "staff_username": f"member:{customer['id']}",
        "staff_name": customer["name"],
        "staff_role": "สมาชิกผู้ขาย",
        "farm_id": next_id,
        "farm_name": farm_name,
        "veggie_name": veggie_name,
        "added_qty": stock,
        "previous_stock": 0,
        "new_stock": stock,
        "note": "สมาชิกวางขายสินค้าใหม่",
    })
    save_data(data)

    flash(f"วางขายสินค้า '{veggie_name}' ({farm_name}) เรียบร้อยแล้ว", "success")
    return redirect(url_for("member_products"))


@app.route("/member/products/restock/<int:farm_id>", methods=["POST"])
@customer_required
def member_restock_product(farm_id: int):
    """Allow a member to add more stock to their own product listing."""
    try:
        added_qty = int(request.form.get("added_qty", 0))
    except (TypeError, ValueError):
        flash("กรุณาระบุจำนวนสต๊อกที่เพิ่มเป็นตัวเลขจำนวนเต็ม", "warning")
        return redirect(url_for("member_products"))

    if added_qty <= 0:
        flash("จำนวนสต๊อกที่เพิ่มต้องมากกว่า 0 กิโลกรัม", "warning")
        return redirect(url_for("member_products"))

    data = load_data()
    customer = get_current_customer(data)
    assert customer is not None
    farm = find_farm(data, farm_id)
    if not farm or farm.get("owner_member_id") != customer["id"]:
        flash("คุณไม่มีสิทธิ์จัดการสต๊อกสินค้าของผู้อื่น", "danger")
        return redirect(url_for("member_products"))

    previous_stock = int(farm["stock"])
    farm["stock"] = previous_stock + added_qty
    data["harvest_logs"].append({
        "logged_at": now_str(),
        "staff_username": f"member:{customer['id']}",
        "staff_name": customer["name"],
        "staff_role": "สมาชิกผู้ขาย",
        "farm_id": farm_id,
        "farm_name": farm["farm_name"],
        "veggie_name": farm["veggie_name"],
        "added_qty": added_qty,
        "previous_stock": previous_stock,
        "new_stock": farm["stock"],
        "note": "สมาชิกเติมสต๊อกสินค้า",
    })
    save_data(data)

    flash(f"เติมสต๊อก {farm['veggie_name']} +{added_qty} กก. สำเร็จ (คงเหลือ {farm['stock']} กก.)", "success")
    return redirect(url_for("member_products"))


@app.route("/member/products/edit/<int:farm_id>", methods=["POST"])
@customer_required
def member_edit_product(farm_id: int):
    """Allow a member to edit their own product listing."""
    parsed = _parse_farm_form()
    if not parsed:
        return redirect(url_for("member_products"))
    farm_name, veggie_name, clean_price, stock = parsed

    data = load_data()
    customer = get_current_customer(data)
    assert customer is not None
    farm = find_farm(data, farm_id)
    if not farm or farm.get("owner_member_id") != customer["id"]:
        flash("คุณไม่มีสิทธิ์แก้ไขสินค้าของผู้อื่น", "danger")
        return redirect(url_for("member_products"))

    farm["farm_name"] = farm_name
    farm["veggie_name"] = veggie_name
    farm["price"] = clean_price
    farm["stock"] = stock
    save_data(data)

    flash(f"บันทึกการแก้ไขสินค้า '{veggie_name}' เรียบร้อยแล้ว", "success")
    return redirect(url_for("member_products"))


@app.route("/member/products/delete/<int:farm_id>", methods=["POST"])
@customer_required
def member_delete_product(farm_id: int):
    """Allow a member to delete their own product listing."""
    data = load_data()
    customer = get_current_customer(data)
    assert customer is not None
    farm = find_farm(data, farm_id)
    if not farm or farm.get("owner_member_id") != customer["id"]:
        flash("คุณไม่มีสิทธิ์ลบสินค้าของผู้อื่น", "danger")
        return redirect(url_for("member_products"))

    data["farms"] = [f for f in data["farms"] if int(f["id"]) != farm_id]
    save_data(data)

    cart: dict[str, int] = dict(session.get("cart", {}))
    if str(farm_id) in cart:
        cart.pop(str(farm_id), None)
        session["cart"] = cart

    flash(f"ลบสินค้า '{farm['veggie_name']}' ออกจากการวางขายแล้ว", "info")
    return redirect(url_for("member_products"))


@app.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate back-office staff or shop owner before accessing /admin."""
    if request.method == "GET":
        if session.get("staff_user"):
            return redirect(url_for("admin"))
        return render_template("login.html")

    username = request.form.get("username", "admin").strip() or "admin"
    password = request.form.get("password", "")

    data = load_data()
    account = next(
        (acc for acc in data["staff_accounts"] if acc.get("username") == username),
        None,
    )
    if not account or not check_password_hash(account.get("password_hash", ""), password):
        flash("ชื่อผู้ใช้หรือรหัสผ่านหลังบ้านไม่ถูกต้อง", "danger")
        return render_template("login.html", username=username)

    session["staff_user"] = {
        "username": account["username"],
        "name": account["name"],
        "role": account["role"],
    }
    flash(f"เข้าสู่ระบบหลังบ้านสำเร็จ ({account['name']} - {account['role']})", "success")
    return redirect(url_for("admin"))


@app.route("/logout")
def logout():
    """Log out from the back-office dashboard."""
    session.pop("staff_user", None)
    flash("ออกจากระบบหลังบ้านแล้ว", "info")
    return redirect(url_for("index"))


@app.route("/admin")
@staff_required
def admin():
    """Render back-office dashboard for staff & owner: restock harvest, manage farms, inspect orders."""
    data = load_data()
    total_stock = sum(int(f["stock"]) for f in data["farms"])
    out_of_stock_count = sum(1 for f in data["farms"] if int(f["stock"]) == 0)

    return render_template(
        "admin.html",
        farms=data["farms"],
        orders=list(reversed(data["orders"])),
        members=list(reversed(data["members"])),
        harvest_logs=list(reversed(data["harvest_logs"])),
        total_sales=get_total_sales(data),
        total_stock=total_stock,
        out_of_stock_count=out_of_stock_count,
        staff_user=session.get("staff_user"),
    )


@app.route("/admin/produce/add-stock", methods=["POST"])
@staff_required
def admin_add_stock():
    """Allow staff or owner to add harvested produce (increase stock) for an existing farm."""
    try:
        farm_id = int(request.form.get("farm_id", 0))
        added_qty = int(request.form.get("added_qty", 0))
    except (TypeError, ValueError):
        flash("กรุณาระบุจำนวนผลผลิต (กก.) เป็นตัวเลขจำนวนเต็ม", "warning")
        return redirect(url_for("admin"))

    note = request.form.get("note", "").strip() or "รับผลผลิตเข้าสต๊อก"
    if added_qty <= 0:
        flash("จำนวนผลผลิตที่เพิ่มต้องมากกว่า 0 กิโลกรัม", "warning")
        return redirect(url_for("admin"))

    data = load_data()
    farm = find_farm(data, farm_id)
    if not farm:
        flash("ไม่พบข้อมูลสวนที่ต้องการเพิ่มผลผลิต", "danger")
        return redirect(url_for("admin"))

    previous_stock = int(farm["stock"])
    farm["stock"] = previous_stock + added_qty

    staff = session.get("staff_user", {})
    data["harvest_logs"].append({
        "logged_at": now_str(),
        "staff_username": staff.get("username", "unknown"),
        "staff_name": staff.get("name", "พนักงาน"),
        "staff_role": staff.get("role", "พนักงาน"),
        "farm_id": farm_id,
        "farm_name": farm["farm_name"],
        "veggie_name": farm["veggie_name"],
        "added_qty": added_qty,
        "previous_stock": previous_stock,
        "new_stock": farm["stock"],
        "note": note,
    })
    save_data(data)

    flash(
        f"เพิ่มผลผลิต {farm['veggie_name']} ({farm['farm_name']}) +{added_qty} กก. "
        f"สำเร็จ (สต๊อกใหม่: {farm['stock']} กก.)",
        "success",
    )
    return redirect(url_for("admin"))


@app.route("/admin/farm/add", methods=["POST"])
@staff_required
def admin_add_farm():
    """Add a new farm and vegetable product from the back-office."""
    parsed = _parse_farm_form()
    if not parsed:
        return redirect(url_for("admin"))
    farm_name, veggie_name, clean_price, stock = parsed

    data = load_data()
    next_id = max((int(f["id"]) for f in data["farms"]), default=0) + 1

    data["farms"].append({
        "id": next_id,
        "farm_name": farm_name,
        "veggie_name": veggie_name,
        "price": clean_price,
        "stock": stock,
    })

    staff = session.get("staff_user", {})
    data["harvest_logs"].append({
        "logged_at": now_str(),
        "staff_username": staff.get("username", "unknown"),
        "staff_name": staff.get("name", "พนักงาน"),
        "staff_role": staff.get("role", "พนักงาน"),
        "farm_id": next_id,
        "farm_name": farm_name,
        "veggie_name": veggie_name,
        "added_qty": stock,
        "previous_stock": 0,
        "new_stock": stock,
        "note": "เพิ่มสวน/สินค้าใหม่เข้าสู่ระบบ",
    })
    save_data(data)

    flash(f"เพิ่มสวนใหม่ '{farm_name}' ({veggie_name}) เรียบร้อยแล้ว", "success")
    return redirect(url_for("admin"))


@app.route("/admin/farm/edit/<int:farm_id>", methods=["POST"])
@staff_required
def admin_edit_farm(farm_id: int):
    """Edit farm details, price, or stock count."""
    parsed = _parse_farm_form()
    if not parsed:
        return redirect(url_for("admin"))
    farm_name, veggie_name, clean_price, stock = parsed

    data = load_data()
    farm = find_farm(data, farm_id)
    if not farm:
        flash("ไม่พบสวนที่ต้องการแก้ไข", "danger")
        return redirect(url_for("admin"))

    farm["farm_name"] = farm_name
    farm["veggie_name"] = veggie_name
    farm["price"] = clean_price
    farm["stock"] = stock
    save_data(data)

    flash(f"บันทึกการแก้ไข '{veggie_name}' ({farm_name}) เรียบร้อยแล้ว", "success")
    return redirect(url_for("admin"))


@app.route("/admin/farm/delete/<int:farm_id>", methods=["POST"])
@staff_required
def admin_delete_farm(farm_id: int):
    """Delete a farm from the catalog."""
    data = load_data()
    farm = find_farm(data, farm_id)
    if not farm:
        flash("ไม่พบสวนที่ต้องการลบ", "danger")
        return redirect(url_for("admin"))

    data["farms"] = [f for f in data["farms"] if int(f["id"]) != farm_id]
    save_data(data)
    flash(f"ลบสวน '{farm['farm_name']}' ออกจากระบบแล้ว", "info")
    return redirect(url_for("admin"))


if __name__ == "__main__":
    load_data()
    app.run(debug=True, host="127.0.0.1", port=5000)
