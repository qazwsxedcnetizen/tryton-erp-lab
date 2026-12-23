"""Tryton 7.8 isolated acceptance scenario. Only synthetic records."""
import os
import secrets
import sys
import re
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path
from contextlib import closing

# Never use a caller's database name or production URL. Tryton tests drop/recreate DB_NAME.
postgres = __name__ == '__main__' and sys.argv[1:] == ['--postgres']
name, uri = 'lab', 'sqlite://'
if postgres:
    password = os.environ.get('LAB_PASSWORD', '')
    if not re.fullmatch(r'[0-9a-f]{32,128}', password):
        raise ValueError('LAB_PASSWORD must be 32-128 lowercase hex characters')
    name = 'lab_' + secrets.token_hex(8)
    uri = f'postgresql://labuser:{password}@db:5432/'
run = Path(tempfile.mkdtemp(prefix='materials-erp-'))
for key in list(os.environ):
    if key.startswith('TRYTOND_') or key in {'DB_CACHE', 'DB_NAME'}:
        del os.environ[key]
os.environ.update(DB_NAME=name, TRYTOND_DATABASE__URI=uri,
                  TRYTOND_DATABASE__PATH=str(run))
from trytond import config
config.set('database', 'path', str(run))
config.set('database', 'uri', uri)
from trytond.tests.tools import activate_modules, set_user
from trytond.modules.company.tests.tools import create_company, get_company
from trytond.modules.account.tests.tools import create_chart, create_fiscalyear, get_accounts
from trytond.modules.account_invoice.tests.tools import set_fiscalyear_invoice_sequences
from proteus import Model
from trytond.model.modelstorage import AccessError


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


def permissions(cfg, parties):
    admin = cfg.user
    User = Model.get('res.user')
    company = get_company()
    drafts = {}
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
            for kind in (role, other):
                proxy = Model.get(kind+'.'+kind)._proxy
                values = {'party': parties[kind], 'company': company.id}
                try:
                    ids = proxy.create([values], cfg.context)
                except AccessError as exc:
                    if kind == role:
                        raise
                    print('DENIED', role, kind, str(exc).splitlines()[0])
                else:
                    check(kind == role and len(ids)==1, role+' saved own draft')
                    drafts[kind] = ids[0]
        finally:
            set_user(admin)
    for kind, draft in drafts.items():
        records = Model.get(kind+'.'+kind).find([('state','=','draft')])
        check([row.id for row in records] == [draft], kind+' has exactly one authorized draft')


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
    permissions(cfg, {'purchase':purchase.party.id, 'sale':sale.party.id})
    if postgres:
        from pg_audit import audit
        audit(name, run, check)
        return
    original = run/'lab.sqlite'
    rows = snapshot(original)
    for src, dst in [(original,run/'backup.sqlite'), (run/'backup.sqlite',run/'restore.sqlite')]:
        with closing(sqlite3.connect(src)) as source, closing(sqlite3.connect(dst)) as target:
            source.backup(target)
    restored = run/'restore.sqlite'
    check(snapshot(restored) == rows, 'restored moves match originals')
    # Shift one unit on both legs in a disposable copy. The closing balance stays the same.
    with closing(sqlite3.connect(restored)) as db:
        with db:
            changed = db.execute("""UPDATE stock_move SET quantity=quantity+1
                WHERE state='done' AND (from_location IN (SELECT id FROM stock_location WHERE code='STO')
                OR to_location IN (SELECT id FROM stock_location WHERE code='STO'))""")
            check(changed.rowcount == 2, 'injected two offsetting errors in restore copy')
    altered = snapshot(restored)
    diffs = [(a[0],a[3],b[3]) for a,b in zip(rows,altered) if a!=b]
    check(len(diffs)==2, f'detected two changed moves (id, expected, actual): {diffs}')
    with closing(sqlite3.connect(run/'backup.sqlite')) as backup, closing(sqlite3.connect(restored)) as db:
        backup.backup(db)
    check(snapshot(restored) == rows, 'recovered clean copy after fault injection')
    for row in rows:
        print(*row)


if __name__ == '__main__':
    main()
