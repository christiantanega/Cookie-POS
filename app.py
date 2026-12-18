from html import escape
from itertools import groupby
from re import fullmatch
from secrets import token_hex

from localweb import HIDDEN, serve


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT, price INTEGER, stock INTEGER CHECK(stock>=0),
            active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY, ticket TEXT UNIQUE, sold TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS lines(sale INTEGER REFERENCES sales, product INTEGER REFERENCES products,
            price INTEGER, qty INTEGER CHECK(qty>0), name TEXT, PRIMARY KEY(sale, product));
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not any(c[1] == "active" for c in db.execute("PRAGMA table_info(products)")):
            db.execute("ALTER TABLE products ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
        if not any(c[1] == "name" for c in db.execute("PRAGMA table_info(lines)")):
            db.execute("ALTER TABLE lines ADD COLUMN name TEXT")
            db.execute("UPDATE lines SET name=(SELECT name FROM products WHERE id=lines.product)")
        db.executemany("INSERT OR IGNORE INTO products(id,name,price,stock) VALUES(?,?,?,?)", [
            (1,"Chocolate chunk",350,24),(2,"Brown butter pecan",400,18),
            (3,"Double cocoa",375,16),(4,"Lemon shortbread",300,20),
            (5,"Oatmeal raisin",325,18),(6,"Ginger molasses",350,12)])


def checkout(db, cart, ticket):
    if not ticket or len(ticket) > 80 or not cart or any(not 1 <= n <= 1000000 for n in cart.values()):
        raise ValueError("Choose at least one cookie and enter a valid quantity.")
    with db:
        sale = db.execute("INSERT OR IGNORE INTO sales(ticket) VALUES(?)", (ticket,))
        if not sale.rowcount:
            return
        for pid, qty in cart.items():
            if not db.execute("UPDATE products SET stock=stock-? WHERE id=? AND active=1 AND stock>=?",
                              (qty, pid, qty)).rowcount:
                raise ValueError("A cookie is unavailable or there is not enough stock. No cookies were sold.")
            db.execute("INSERT INTO lines(sale,product,price,qty,name) SELECT ?,id,price,?,name FROM products WHERE id=?",
                       (sale.lastrowid, qty, pid))


def restock(db, pid, qty):
    if not 1 <= qty <= 1000000:
        raise ValueError("Batch size must be between 1 and 1,000,000.")
    with db:
        if not db.execute("UPDATE products SET stock=stock+? WHERE id=? AND active=1", (qty, pid)).rowcount:
            raise ValueError("Unknown cookie.")


def money(cents):
    return f"${cents//100}.{cents%100:02}"


def submit(db, path, f):
    if path == "/checkout":
        cart = {int(k[1:]): int(v or 0) for k,v in f.items() if k.startswith("q")}
        checkout(db, {k:v for k,v in cart.items() if v}, f.get("ticket", ""))
        return "/#sale-recorded"
    if path == "/restock":
        restock(db, int(f["product"]), int(f["quantity"]))
        return "/inventory"
    if path in ("/cookies/add", "/cookies/rename"):
        name = f.get("name", "").strip()
        if not 1 <= len(name) <= 80:
            raise ValueError("Enter a cookie name between 1 and 80 characters.")
    if path == "/cookies/add":
        price = fullmatch(r"([0-9]{1,6})(?:\.([0-9]{1,2}))?", f.get("price", "").strip())
        if not price:
            raise ValueError("Enter a price from $0.01 to $999,999.99 with up to two decimal places.")
        cents = int(price[1]) * 100 + int((price[2] or "").ljust(2, "0"))
        if not cents:
            raise ValueError("Price must be at least $0.01.")
        with db:
            db.execute("INSERT INTO products(name,price,stock) VALUES(?,?,0)", (name, cents))
        return "/inventory"
    if path in ("/cookies/rename", "/cookies/remove"):
        pid = f.get("product", "")
        with db:
            if path == "/cookies/rename":
                changed = db.execute("UPDATE products SET name=? WHERE id=? AND active=1", (name, pid))
            else:
                changed = db.execute("UPDATE products SET active=0 WHERE id=? AND active=1", (pid,))
            if not changed.rowcount:
                raise ValueError("This cookie type is no longer in inventory.")
        return "/inventory"
    raise KeyError(path)


def render(db, path):
    titles = {"/":"Bakery counter", "/inventory":"Batch inventory", "/history":"Sale history"}
    title = titles[path]
    products = [(pid, escape(name), price, stock) for pid,name,price,stock in
                db.execute("SELECT id,name,price,stock FROM products WHERE active=1 ORDER BY id")]
    if path == "/":
        cards = "".join(f'''<label class="cookie"><small>BAKE № {pid:02}</small><strong>{name}</strong>
            <span>{money(price)} · {stock} available</span><span class="qty">Quantity
            <input name="q{pid}" type="number" data-price="{price}" value="0" min="0" max="{stock}"
            aria-label="{name} quantity" {'disabled' if not stock else ''}></span></label>'''
            for pid,name,price,stock in products)
        body = f'''<p>Select quantities to build a ticket.</p><form id="checkout" method="post" action="/checkout">
            {HIDDEN}<input type="hidden" name="ticket" value="{token_hex(16)}"><div class="grid">{cards}</div>
            <aside><div>Ticket total<br><output id="total" aria-live="polite">$0.00</output></div>
            <div class="checkout-action"><p id="sale-recorded" role="status"></p>
            <button>Record sale</button></div></aside></form>''' + '''<script>
            const form = document.querySelector('#checkout');
            const grid = form.querySelector('.grid');
            const button = form.querySelector('button');
            const status = document.querySelector('#sale-recorded');
            let confirmationTimer;
            function confirmSale() {
                status.textContent = 'Sale recorded.';
                confirmationTimer = setTimeout(() => { status.textContent = ''; }, 2250);
            }
            function total() {
                let n = 0;
                for (const i of grid.querySelectorAll('[data-price]')) n += (i.valueAsNumber || 0) * i.dataset.price;
                document.querySelector('#total').value = '$' + (n / 100).toFixed(2);
            }
            form.addEventListener('input', total);
            addEventListener('pageshow', () => {
                total();
                if (location.hash === '#sale-recorded') {
                    confirmSale();
                    history.replaceState(null, '', '/');
                }
            });
            form.addEventListener('submit', async event => {
                event.preventDefault();
                if (button.hasAttribute('aria-disabled')) return;
                const body = new URLSearchParams(new FormData(form));
                button.setAttribute('aria-disabled', 'true');
                grid.inert = true;
                clearTimeout(confirmationTimer);
                status.textContent = '';
                delete status.dataset.error;
                try {
                    const response = await fetch(form.action, {method: 'POST', body});
                    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
                    if (!response.ok) {
                        throw new Error(response.status === 400 ? page.querySelector('main p')?.textContent : '');
                    }
                    const nextGrid = page.querySelector('#checkout .grid');
                    if (nextGrid) {
                        grid.replaceChildren(...nextGrid.childNodes);
                        form.elements.ticket.value = page.querySelector('#checkout [name="ticket"]').value;
                    } else {
                        grid.textContent = 'No cookie types in inventory.';
                        button.disabled = true;
                    }
                    total();
                    confirmSale();
                } catch (error) {
                    status.dataset.error = '';
                    status.textContent = error.message && error.name === 'Error' ? error.message
                        : 'Could not confirm the sale. Try again.';
                } finally {
                    grid.inert = false;
                    button.removeAttribute('aria-disabled');
                }
            });
            </script>''' if cards else '''
            <article>No cookie types yet. <a href="/inventory">Add one in Inventory</a>.</article>'''
    elif path == "/inventory":
        add_form = f'''<h2>Add a cookie type</h2><p>New types start with zero stock. Use Add batch to stock them.</p>
            <form class="row" method="post" action="/cookies/add">{HIDDEN}
            <label class="cookie-field">Cookie name <input name="name" maxlength="80" required></label>
            <label class="cookie-field">Price ($) <input name="price" type="number" min="0.01" max="999999.99"
            step="0.01" inputmode="decimal" required></label><button>Add cookie type</button></form>'''
        rows = "".join(
            f'''<div class="row">
            <div><strong>{name}</strong><small>{stock} on hand · {money(price)} each</small></div>
            <form class="stock-actions" method="post" action="/restock">{HIDDEN}
            <input type="hidden" name="product" value="{pid}">
            <label>Batch size <input name="quantity" aria-label="{name} batch size" type="number" min="1" max="1000000" required></label>
            <button>Add batch</button></form>
            <details class="cookie-settings"><summary aria-label="Edit cookie type: {name}">Edit cookie type</summary>
            <form class="stock-actions" method="post" action="/cookies/rename">{HIDDEN}
            <input type="hidden" name="product" value="{pid}">
            <label class="cookie-field">Cookie name <input name="name" value="{name}" maxlength="80" required></label>
            <button>Save name</button></form>
            <form class="stock-actions" method="post" action="/cookies/remove" aria-label="Remove {name}"
            onsubmit="return confirm('Remove this cookie type and hide any remaining stock? Past sales will stay in History.')">
            {HIDDEN}<input type="hidden" name="product" value="{pid}">
            <button class="remove-cookie">Remove cookie type</button>
            <small>Hides this type and any remaining stock. Past sales stay in History.</small></form>
            </details></div>''' for pid,name,price,stock in products)
        body = add_form + "<h2>Current cookie types</h2>" + (rows or "<p>No cookie types in inventory.</p>")
    else:
        records = db.execute("""SELECT s.id,datetime(s.sold,'localtime'),l.name,l.price,l.qty FROM sales s
            JOIN lines l ON l.sale=s.id ORDER BY s.id DESC,l.product""")
        receipts = []
        for (sid, sold), group in groupby(records, lambda r: r[:2]):
            lines = list(group)
            receipts.append(f'<article><header><b>Ticket #{sid:04}</b><b>{money(sum(p*q for _,_,_,p,q in lines))}</b></header>'
                + f'<small>{sold}</small>' + "".join(f'<p>{q} × {escape(name)} · {money(p)} each</p>' for _,_,name,p,q in lines) + '</article>')
        body = "".join(receipts) or '<article>No sales yet. <a href="/">Start a counter ticket</a>.</article>'
    nav = "".join(f'<a href="{k}" '+('aria-current="page"' if k==path else '')+f'>{v}</a>' for k,v in
                  [("/","Counter"),("/inventory","Inventory"),("/history","History")])
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>{title} | Cookie POS</title><link rel="stylesheet" href="/style.css">
        <main><header><b class="brand">Cookie POS</b><nav>{nav}</nav></header><h1>{title}</h1>{body}</main></html>'''


if __name__ == "__main__":
    serve(8761, "bakery.sqlite3", initialize, render, submit)
