from django.db import migrations


def copy_order_ids(apps, schema_editor):
    PayPalOrder = apps.get_model('paypal_app', 'PayPalOrder')
    Invoice = apps.get_model('invoice_app', 'Invoice')
    database = schema_editor.connection.alias
    orders = PayPalOrder.objects.using(database)
    if orders.filter(invoice__isnull=True).exists():
        raise RuntimeError('Resolve existing PayPal orders without invoices before migrating.')

    for order_id, invoice_id in orders.values_list('order_id', 'invoice_id').iterator():
        Invoice.objects.using(database).filter(pk=invoice_id).update(paypal_order_id=order_id)


class Migration(migrations.Migration):
    dependencies = [
        ('invoice_app', '0002_invoice_paypal_order_id'),
        ('paypal_app', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(copy_order_ids),
        migrations.DeleteModel(name='PayPalOrder'),
    ]
