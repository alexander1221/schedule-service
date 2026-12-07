from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("timetable", "0008_v0140_unique_approved_variant")]

    operations = [
        migrations.AddField(
            model_name="semester",
            name="teacher_min_per_day_hard",
            field=models.BooleanField(default=False, verbose_name="жёсткий минимум пар в день приезда"),
        ),
        migrations.AlterField(
            model_name="semester",
            name="teacher_min_per_day",
            field=models.PositiveSmallIntegerField(
                blank=True,
                default=2,
                help_text="Учитываются пары на площадке. Пусто — не учитывать",
                null=True,
                verbose_name="минимум пар у преподавателя в день приезда",
            ),
        ),
    ]
