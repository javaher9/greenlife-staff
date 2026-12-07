(() => {
  const target = 150 * 1024;
  const ceiling = 256 * 1024;
  if (!window.createImageBitmap || !window.DataTransfer || !window.File || !HTMLCanvasElement.prototype.toBlob) return;
  document.querySelectorAll('[data-request-photo]').forEach(input => {
    const form = input.form;
    const status = form.querySelector('[data-request-photo-status]');
    let pending = null;
    input.addEventListener('change', () => {
      const original = input.files[0];
      status.textContent = '';
      if (!original || original.size <= target || !/^image\/(jpeg|png|webp)$/.test(original.type)) return;
      status.textContent = 'در حال کم‌حجم کردن عکس…';
      pending = (async () => {
        const image = await createImageBitmap(original);
        try {
          if (image.width * image.height > 24_000_000) return;
          const scale = Math.min(1, 1800 / Math.max(image.width, image.height));
          const canvas = document.createElement('canvas');
          canvas.width = Math.max(1, Math.round(image.width * scale));
          canvas.height = Math.max(1, Math.round(image.height * scale));
          const ctx = canvas.getContext('2d');
          ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
          for (const quality of [.86, .78, .70]) {
            const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
            if (blob && blob.type === 'image/jpeg' && blob.size < original.size &&
                (blob.size <= target || (quality === .70 && blob.size <= ceiling))) {
              if (input.files[0] !== original) return;
              const files = new DataTransfer();
              files.items.add(new File([blob], 'document.jpg', {type: 'image/jpeg'}));
              input.files = files.files;
              status.textContent = `حجم آمادهٔ ارسال: ${Math.ceil(blob.size / 1024)} کیلوبایت`;
              return;
            }
          }
        } finally { image.close(); }
      })().catch(() => {}).finally(() => {
        if (input.files[0] === original) status.textContent = 'حجم عکس موقع ثبت کنترل می‌شود.';
      });
      const job = pending;
      job.finally(() => { if (pending === job) pending = null; });
    });
    form.addEventListener('submit', async event => {
      if (!pending) return;
      event.preventDefault();
      const submitter = event.submitter;
      if (form.dataset.photoWaiting) return;
      form.dataset.photoWaiting = 'true';
      while (pending) await pending;
      delete form.dataset.photoWaiting;
      if (submitter) form.requestSubmit(submitter); else form.requestSubmit();
    });
  });
})();
