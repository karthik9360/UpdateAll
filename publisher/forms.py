import shutil
import subprocess
import tempfile
from pathlib import Path

from django import forms
from PIL import Image, UnidentifiedImageError

from .models import PlatformPublication

MAX_UPLOAD_SIZE = 512 * 1024 * 1024
VIDEO_SUFFIXES = {".mp4"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
VIDEO_DURATION_LIMITS = {
    "youtube": (12 * 60 * 60, "12 hours"),
    "instagram": (15 * 60, "15 minutes"),
    "x": (20 * 60, "20 minutes"),
}


def probe_video_duration(uploaded_file):
    executable = shutil.which("ffprobe")
    if not executable:
        raise forms.ValidationError(
            "Install FFmpeg (including ffprobe) to validate video duration."
        )

    try:
        if hasattr(uploaded_file, "temporary_file_path"):
            video_path = uploaded_file.temporary_file_path()
            return _run_ffprobe(executable, video_path)

        with tempfile.TemporaryDirectory() as temporary_directory:
            video_path = Path(temporary_directory) / "upload.mp4"
            with video_path.open("wb") as temporary_file:
                for chunk in uploaded_file.chunks():
                    temporary_file.write(chunk)
            return _run_ffprobe(executable, str(video_path))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise forms.ValidationError(
            "Could not read the video's duration. Check that the MP4 is valid."
        ) from exc


def _run_ffprobe(executable, video_path):
    result = subprocess.run(
        [
            executable,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            video_path,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    duration = float(result.stdout.strip())
    if duration <= 0:
        raise ValueError("Video duration must be positive.")
    return duration


class PublishForm(forms.Form):
    media = forms.FileField(
        required=False,
        help_text=(
            "MP4 video or JPG/PNG image. Instagram accepts MP4 video or eligible JPEG "
            "photos; X and Facebook also accept text-only posts."
        ),
    )
    platforms = forms.MultipleChoiceField(
        choices=PlatformPublication.Platform.choices,
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Choose at least one platform."},
    )
    description = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 5}),
        max_length=5000,
    )
    tags = forms.CharField(
        required=False,
        help_text="Comma-separated tags. For example: travel, weekend, food",
        widget=forms.TextInput(attrs={"placeholder": "travel, weekend, food"}),
    )

    def clean_media(self):
        media = self.cleaned_data.get("media")
        if media is None:
            return media
        if media.size > MAX_UPLOAD_SIZE:
            raise forms.ValidationError("Files must be 512 MB or smaller.")

        suffix = Path(media.name).suffix.lower()
        if suffix not in VIDEO_SUFFIXES | IMAGE_SUFFIXES:
            raise forms.ValidationError("Use an MP4 video or a JPG/PNG image.")
        return media

    def clean_tags(self):
        raw_tags = self.cleaned_data.get("tags", "")
        tags = []
        for value in raw_tags.split(","):
            tag = value.strip().lstrip("#").strip()
            if tag and tag not in tags:
                tags.append(tag)
        if len(tags) > 30:
            raise forms.ValidationError("Enter no more than 30 tags.")
        if any(len(tag) > 100 for tag in tags):
            raise forms.ValidationError("Each tag must be 100 characters or fewer.")
        return tags

    def clean(self):
        cleaned_data = super().clean()
        platforms = cleaned_data.get("platforms", [])
        media = cleaned_data.get("media")
        if not platforms:
            return cleaned_data

        selected = set(platforms)
        if media is None:
            if selected.intersection(
                {
                    PlatformPublication.Platform.YOUTUBE,
                    PlatformPublication.Platform.INSTAGRAM,
                }
            ):
                self.add_error("media", "YouTube and Instagram require a media file.")
            return cleaned_data

        suffix = Path(media.name).suffix.lower()
        if (
            PlatformPublication.Platform.YOUTUBE in selected
            and suffix not in VIDEO_SUFFIXES
        ):
            self.add_error("media", "YouTube requires an MP4 video.")
        if (
            PlatformPublication.Platform.INSTAGRAM in selected
            and suffix in IMAGE_SUFFIXES
        ):
            self._validate_instagram_photo(media, suffix)
        if suffix in VIDEO_SUFFIXES:
            limits = [
                (platform, VIDEO_DURATION_LIMITS[platform])
                for platform in selected
                if platform in VIDEO_DURATION_LIMITS
            ]
            if "x" in selected and media.size > 512_000_000:
                self.add_error("media", "X videos must be 512 MB or smaller.")
            if limits:
                try:
                    duration = probe_video_duration(media)
                except forms.ValidationError as exc:
                    self.add_error("media", exc)
                else:
                    for platform, (maximum, label) in limits:
                        if duration > maximum:
                            platform_name = dict(
                                PlatformPublication.Platform.choices
                            )[platform]
                            self.add_error(
                                "media",
                                f"{platform_name} videos must be {label} or shorter.",
                            )
        elif suffix in {".jpg", ".jpeg", ".png"} and "x" in selected:
            if media.size > 5 * 1024 * 1024:
                self.add_error("media", "X photos must be 5 MB or smaller.")
        return cleaned_data

    def _validate_instagram_photo(self, media, suffix):
        if suffix not in {".jpg", ".jpeg"}:
            self.add_error("media", "Instagram photo publishing requires a JPEG image.")
            return
        if media.size > 8 * 1024 * 1024:
            self.add_error("media", "Instagram photos must be 8 MB or smaller.")
            return

        try:
            media.seek(0)
            with Image.open(media) as image:
                image_format = image.format
                width, height = image.size
                image.verify()
        except (
            OSError,
            UnidentifiedImageError,
            Image.DecompressionBombError,
            ValueError,
        ):
            self.add_error("media", "The Instagram photo is not a valid image.")
            return
        finally:
            media.seek(0)

        if image_format != "JPEG":
            self.add_error("media", "Instagram photo publishing requires a JPEG image.")
            return
        ratio = width / height
        if not 320 <= width <= 1440 or not 0.8 <= ratio <= 1.91:
            self.add_error(
                "media",
                "Instagram photos must be 320–1440 pixels wide with an aspect ratio "
                "between 4:5 and 1.91:1.",
            )
