from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('invoice_app', '0001_initial')]

    operations = [
        migrations.AddField(
            model_name='invoice',
            name='paypal_order_id',
            field=models.CharField(blank=True, max_length=64, null=True, unique=True),
        ),
    ]
