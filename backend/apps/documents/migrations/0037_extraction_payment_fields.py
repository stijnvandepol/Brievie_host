"""Three proposal fields for payment details (spec S 8.1): IBAN, payee, reference."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0036_kind_type_index"),
    ]

    operations = [
        migrations.AlterField(
            model_name="extraction",
            name="field",
            field=models.CharField(
                choices=[
                    ("sender", "Sender"),
                    ("document_type", "Document Type"),
                    ("letter_date", "Letter Date"),
                    ("summary", "Summary"),
                    ("action_type", "Action Type"),
                    ("action_description", "Action Description"),
                    ("action_deadline", "Action Deadline"),
                    ("invoice_number", "Invoice Number"),
                    ("invoice_due_date", "Invoice Due Date"),
                    ("invoice_amount_incl", "Invoice Amount Incl"),
                    ("invoice_iban", "Invoice Iban"),
                    ("invoice_payee", "Invoice Payee"),
                    ("invoice_payment_reference", "Invoice Payment Reference"),
                ],
                max_length=30,
            ),
        ),
    ]
