from io import BytesIO
import warnings

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError

TARGET_BYTES = 150 * 1024
MAX_BYTES = 256 * 1024
MAX_SOURCE = 8 * 1024 * 1024
MAX_PIXELS = 24_000_000


def compress_request_image(upload):
    """Keep only a bounded metadata-free JPEG; never persist the original."""
    if upload.size > MAX_SOURCE:
        raise ValidationError('عکس بزرگ‌تر از 8 مگابایت است؛ عکس را برش دهید یا دوباره بگیرید.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(upload) as source:
                if source.format not in ('JPEG', 'PNG', 'WEBP') or source.width * source.height > MAX_PIXELS or getattr(source, 'n_frames', 1) != 1:
                    raise ValueError('unsupported image')
                image = ImageOps.exif_transpose(source).convert('RGBA')
        # Pasting into a fresh image removes GPS, comments, and color metadata.
        flat = Image.new('RGB', image.size, 'white')
        flat.paste(image, mask=image.getchannel('A'))
        for longest_edge in (1800, 1500, 1250, 1000):
            frame = flat.copy()
            frame.thumbnail((longest_edge, longest_edge), Image.Resampling.LANCZOS)
            for quality in (84, 76, 68):
                out = BytesIO()
                # 4:4:4 preserves fine colored text and stamp edges.
                frame.save(out, format='JPEG', quality=quality, optimize=True, subsampling=0)
                data = out.getvalue()
                if len(data) <= TARGET_BYTES or (quality == 68 and len(data) <= MAX_BYTES):
                    return data
    except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValidationError('عکس معتبر نیست. یک عکس JPG، PNG یا WebP بارگذاری کنید.')
    raise ValidationError('عکس با اندازهٔ قابل‌قبول آماده نشد. حاشیه‌های اضافی را برش دهید و دوباره امتحان کنید.')
