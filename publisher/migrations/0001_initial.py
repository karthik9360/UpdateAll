from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="ContentPost",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("media", models.FileField(blank=True, upload_to="uploads/%Y/%m/%d/")),
                ("description", models.TextField()),
                ("tags", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="PlatformPublication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("platform", models.CharField(choices=[("youtube", "YouTube"), ("instagram", "Instagram"), ("x", "X"), ("facebook", "Facebook")], max_length=20)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("uploading", "Uploading"), ("succeeded", "Succeeded"), ("failed", "Failed")], default="pending", max_length=12)),
                ("error_message", models.TextField(blank=True)),
                ("published_url", models.URLField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("post", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="publications", to="publisher.contentpost")),
            ],
            options={"ordering": ["id"]},
        ),
        migrations.AddConstraint(
            model_name="platformpublication",
            constraint=models.UniqueConstraint(fields=("post", "platform"), name="unique_platform_per_post"),
        ),
    ]
