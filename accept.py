"""Tryton 7.8 isolated acceptance scenario. Only synthetic records."""
import os
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path
from contextlib import closing

# Force an empty, isolated SQLite directory before loading any Tryton modules.
run = Path(tempfile.mkdtemp(prefix='materials-erp-'))
for key in list(os.environ):
    if key.startswith('TRYTOND_') or key in {'DB_CACHE', 'DB_NAME'}:
        del os.environ[key]
os.environ.update(DB_NAME='lab', TRYTOND_DATABASE__URI='sqlite://',
                  TRYTOND_DATABASE__PATH=str(run))
from trytond import config
config.set('database', 'path', str(run))
config.set('database', 'uri', 'sqlite://')
from trytond.tests.tools import activate_modules, set_user
from trytond.modules.company.tests.tools import create_company, get_company
from trytond.modules.account.tests.tools import create_chart, create_fiscalyear, get_accounts
from trytond.modules.account_invoice.tests.tools import set_fiscalyear_invoice_sequences
from proteus import Model


def check(ok, label):
    if not ok:
        raise RuntimeError(label)
    print('PASS', label, flush=True)


def configure():
    check(config.get('database','path') == str(run) and not any(run.iterdir()), 'isolated database')
    cfg = activate_modules(['purchase', 'sale'], create_company, create_chart)
    year = set_fiscalyear_invoice_sequences(create_fiscalyear())
    year.click('create_period')
    accounts = get_accounts()
    category = Model.get('product.category')(name='地面材料')
    category.accounting = True
    category.account_expense = accounts['expense']
    category.account_revenue = accounts['revenue']
    category.save()
    unit, = Model.get('product.uom').find([('name', '=', 'Unit')])
    tile = Model.get('product.template')(name='T600 防滑砖（箱）')
    tile.default_uom = unit
    tile.type = 'goods'
    tile.salable = tile.purchasable = True
    tile.list_price = Decimal('80')
    tile.account_category = category
    tile.save()
    product, = tile.products
    return cfg, product


def order(kind, name, product, qty, price):
    party = Model.get('party.party')(name=name)
    party.save()
    doc = Model.get(kind + '.' + kind)()
    doc.party = party
    line = doc.lines.new()
    line.product = product
    line.quantity = qty
    line.unit_price = Decimal(price)
    doc.click('quote')
    doc.click('confirm')
    check(doc.total_amount == qty * Decimal(price), f'{kind} {doc.number} amount={doc.total_amount}')
    return doc


def permissions(cfg):
    admin = cfg.user
    User = Model.get('res.user')
    for role, other in [('purchase','sale'), ('sale','purchase')]:
        group_name = {'purchase': 'Purchase', 'sale': 'Sales'}[role]
        group, = Model.get('res.group').find([('name', '=', group_name)])
        user = User(name=role, login=role)
        user.companies.append(get_company())
        user.company = get_company()
        user.groups.append(group)
        user.save()
        set_user(user.id)
        try:
            access = Model.get('ir.model.access').get_access([role+'.'+role,other+'.'+other], {})
            check(access[role+'.'+role]['create'] and not access[other+'.'+other]['create'],
                  role+' can create own orders only')
        finally:
            set_user(admin)


def snapshot(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        integrity = db.execute('PRAGMA integrity_check').fetchone()
        rows = db.execute("""SELECT m.id, a.code, b.code, m.quantity
            FROM stock_move m JOIN stock_location a ON a.id=m.from_location
            JOIN stock_location b ON b.id=m.to_location
            WHERE m.state='done' ORDER BY m.id""").fetchall()
        balance = sum(q * ((target=='STO') - (source=='STO')) for _,source,target,q in rows)
        check(integrity == ('ok',) and balance == 15, f'{path.name} balance={balance}')
        return rows


def main():
    print('Directory:', run, flush=True)
    cfg, product = configure()
    purchase = order('purchase', '示例建材厂', product, 24, '55')
    receipt = Model.get('stock.shipment.in')()
    receipt.supplier = purchase.party
    for move in purchase.moves:
        receipt.incoming_moves.append(Model.get('stock.move')(move.id))
    receipt.save()
    receipt.click('receive')
    receipt.click('do')
    purchase.reload()
    check(purchase.shipment_state == 'received', 'purchase received')
    sale = order('sale', '示例装饰公司', product, 9, '80')
    shipment, = sale.shipments
    for action in ['assign_try','pick','pack','do']:
        shipment.click(action)
    sale.reload()
    check(shipment.state == 'done' and sale.shipment_state == 'sent', 'sale shipped')
    permissions(cfg)
    original = run/'lab.sqlite'
    rows = snapshot(original)
    for src, dst in [(original,run/'backup.sqlite'), (run/'backup.sqlite',run/'restore.sqlite')]:
        with closing(sqlite3.connect(src)) as source, closing(sqlite3.connect(dst)) as target:
            source.backup(target)
    check(snapshot(run/'restore.sqlite') == rows, 'restored moves match originals')
    for row in rows:
        print(*row)


if __name__ == '__main__':
    main()
