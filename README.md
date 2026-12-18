# Cookie POS

Run `python app.py` (Python 3.10+, no packages) and open http://127.0.0.1:8761. Choose quantities and record a sale. The counter shows a confirmation and is ready for the next ticket. You can review past tickets in History. Inventory reflects sales immediately. Add fresh batches from Inventory. No card payments are processed.

In Inventory, add a cookie type with a name and price, then use **Add batch** to stock it. Open **Edit cookie type** to rename or remove it. Removing a type hides it and its remaining stock from the counter and inventory. Past tickets keep the names and prices recorded for those sales.

SQLite keeps tickets and stock in `bakery.sqlite3`. Stop the app before copying it for backup. Run `python -B -m unittest` to check stock, duplicate ticket protection, and rollback.
