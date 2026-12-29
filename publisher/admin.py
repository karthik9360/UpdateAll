from django.contrib import admin

from .models import ContentPost, PlatformPublication


class PlatformPublicationInline(admin.TabularInline):
    model = PlatformPublication
    extra = 0
    readonly_fields = ("status", "error_message", "published_url", "created_at")


@admin.register(ContentPost)
class ContentPostAdmin(admin.ModelAdmin):
    list_display = ("id", "created_at", "description")
    inlines = [PlatformPublicationInline]
