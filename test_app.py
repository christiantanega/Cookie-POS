import sqlite3
import unittest

import app


class CounterTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        app.initialize(self.db)

    def test_failed_second_line_rolls_back_entire_sale(self):
        before = self.db.execute("select stock from products order by id").fetchall()
        with self.assertRaises(ValueError):
            app.checkout(self.db, {1: 2, 2: before[1][0] + 1}, "ticket1")
        self.assertEqual(before, self.db.execute("select stock from products order by id").fetchall())
        self.assertEqual((0,), self.db.execute("select count(*) from sales").fetchone())

    def test_duplicate_submission_only_bills_once_and_keeps_price_snapshot(self):
        price, stock = self.db.execute("select price,stock from products where id=1").fetchone()
        app.checkout(self.db, {1: 3}, "ticket2")
        app.checkout(self.db, {1: 3}, "ticket2")
        self.db.execute("update products set price=price+5 where id=1")
        self.assertEqual((price, 3), self.db.execute("select price,qty from lines").fetchone())
        self.assertEqual((stock-3,), self.db.execute("select stock from products where id=1").fetchone())

    def test_restock_changes_available_quantity(self):
        stock, = self.db.execute("select stock from products where id=1").fetchone()
        app.restock(self.db, 1, 6)
        app.checkout(self.db, {1: stock + 6}, "ticket3")
        self.assertEqual((0,), self.db.execute("select stock from products where id=1").fetchone())

    def test_checkout_returns_to_counter_with_confirmation_and_keeps_ticket_in_history(self):
        location = app.submit(self.db, "/checkout", {"q1": "2", "ticket": "counter-checkout"})
        self.assertEqual("/#sale-recorded", location)
        counter = app.render(self.db, "/")
        self.assertRegex(counter, r'<div class="checkout-action">\s*'
                        r'<p id="sale-recorded" role="status"></p>\s*<button>Record sale</button>')
        self.assertIn('name="q1" type="number" data-price="350" value="0"', counter)
        self.assertIn("2 × Chocolate chunk", app.render(self.db, "/history"))

    def test_add_cookie_starts_with_zero_stock_and_escapes_name(self):
        self.assertIn('action="/cookies/add"', app.render(self.db, "/inventory"))
        fields = {"name": '  Maple & "Oat"  ', "price": "2.75"}
        self.assertEqual("/inventory", app.submit(self.db, "/cookies/add", fields))
        pid, = self.db.execute("select id from products where name=?", ('Maple & "Oat"',)).fetchone()
        self.assertIn("Maple &amp; &quot;Oat&quot;", app.render(self.db, "/inventory"))
        self.assertIn("$2.75 · 0 available", app.render(self.db, "/"))
        app.restock(self.db, pid, 1)
        app.checkout(self.db, {pid: 1}, "maple")
        self.assertIn("1 × Maple &amp; &quot;Oat&quot; · $2.75", app.render(self.db, "/history"))

    def test_rename_updates_inventory_and_counter_but_not_old_tickets(self):
        app.checkout(self.db, {1: 1}, "before-rename")
        app.submit(self.db, "/cookies/rename", {"product": "1", "name": "Chocolate & Sea Salt"})
        app.checkout(self.db, {1: 1}, "after-rename")
        for path in ("/inventory", "/"):
            page = app.render(self.db, path)
            self.assertIn("Chocolate &amp; Sea Salt", page)
            self.assertNotIn("Chocolate chunk", page)
        history = app.render(self.db, "/history")
        self.assertIn("1 × Chocolate chunk", history)
        self.assertIn("1 × Chocolate &amp; Sea Salt", history)

    def test_remove_hides_cookie_after_restart_without_losing_sales(self):
        app.checkout(self.db, {1: 1}, "before-remove")
        app.submit(self.db, "/cookies/remove", {"product": "1"})
        app.initialize(self.db)
        for path in ("/inventory", "/"):
            self.assertNotIn("Chocolate chunk", app.render(self.db, path))
        self.assertIn("1 × Chocolate chunk", app.render(self.db, "/history"))
        with self.assertRaises(ValueError):
            app.checkout(self.db, {1: 1}, "stale-cart")
        with self.assertRaises(ValueError):
            app.restock(self.db, 1, 1)
        with self.assertRaises(ValueError):
            app.submit(self.db, "/cookies/rename", {"product": "1", "name": "Not active"})
        self.assertEqual((23,), self.db.execute("select stock from products where id=1").fetchone())

    def test_invalid_cookie_details_are_rejected(self):
        cases = [
            ("/cookies/add", {"name": " ", "price": "3.50"}),
            ("/cookies/add", {"name": "Maple", "price": "3.505"}),
            ("/cookies/add", {"name": "Maple", "price": "0"}),
            ("/cookies/rename", {"product": "1", "name": " "}),
            ("/cookies/remove", {"product": "99"}),
        ]
        for path, fields in cases:
            with self.subTest(path=path, fields=fields), self.assertRaises(ValueError):
                app.submit(self.db, path, fields)
        self.assertNotIn("Maple", app.render(self.db, "/inventory"))
        self.assertIn("Chocolate chunk", app.render(self.db, "/inventory"))

    def test_initialize_upgrades_existing_database_without_losing_stock_or_tickets(self):
        legacy = sqlite3.connect(":memory:")
        self.addCleanup(legacy.close)
        legacy.executescript("""
            CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, price INTEGER, stock INTEGER);
            CREATE TABLE sales(id INTEGER PRIMARY KEY, ticket TEXT UNIQUE, sold TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE lines(sale INTEGER REFERENCES sales, product INTEGER REFERENCES products,
                price INTEGER, qty INTEGER, PRIMARY KEY(sale, product));
            INSERT INTO products VALUES(1, 'Legacy cookie', 400, 7);
            INSERT INTO sales(id, ticket) VALUES(1, 'legacy-ticket');
            INSERT INTO lines VALUES(1, 1, 350, 2);
        """)
        app.initialize(legacy)
        self.assertIn("$4.00 · 7 available", app.render(legacy, "/"))
        app.submit(legacy, "/cookies/rename", {"product": "1", "name": "New name"})
        app.initialize(legacy)
        self.assertIn("2 × Legacy cookie · $3.50", app.render(legacy, "/history"))
