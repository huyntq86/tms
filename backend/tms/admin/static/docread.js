/* Đọc chứng từ (ảnh chụp / PDF / XML hóa đơn điện tử / mã QR) để điền sẵn form. Người dùng xem lại rồi mới lưu. */
(function () {
  var SRC = { xml: 'file hóa đơn điện tử (XML)', qr: 'mã QR trên hóa đơn', ai: 'ảnh / PDF', pdf_text: 'chữ trong PDF',
    ocr: 'chữ nhận dạng trên ảnh', 'qr+ai': 'mã QR và ảnh', 'xml+ai': 'file XML' };

  async function readQr(file) {
    if (!('BarcodeDetector' in window) || !file.type.startsWith('image/')) return '';
    try {
      var det = new window.BarcodeDetector({ formats: ['qr_code'] });
      var codes = await det.detect(await createImageBitmap(file));
      return codes.length ? codes[0].rawValue : '';
    } catch (e) { return ''; }
  }

  function setVal(el, v, money) {
    if (!el || v == null || v === '') return false;
    if (el.tagName === 'SELECT') {
      var want = String(v).toLowerCase(), hit = null;
      Array.prototype.forEach.call(el.options, function (o) {
        var t = (o.textContent || '').toLowerCase();
        if (!hit && (o.value.toLowerCase() === want || (want.length > 2 && (t.indexOf(want) >= 0 || want.indexOf(t.trim()) >= 0) && t.trim()))) hit = o;
      });
      if (!hit) return false;
      el.value = hit.value;
    } else {
      el.value = money && window.tmsMoney ? window.tmsMoney.format(String(v)) : v;
    }
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }

  /* opts: kind ('invoice' | 'booking'), map {ô: selector | function(value, all)}, money [ô tiền],
     attach (input file nhận luôn file vừa đọc), status (phần tử hiện kết quả), root (phạm vi tìm selector) */
  window.tmsDocRead = function (button, opts) {
    var root = opts.root || document;
    var picker = document.createElement('input');
    picker.type = 'file';
    picker.accept = opts.kind === 'invoice' ? 'image/*,application/pdf,.xml,text/xml' : 'image/*,application/pdf';
    picker.style.display = 'none';
    document.body.appendChild(picker);
    var status = opts.status || (function () {
      var d = document.createElement('div'); d.className = 'docread-status'; button.insertAdjacentElement('afterend', d); return d;
    })();
    button.addEventListener('click', function (e) { e.preventDefault(); picker.value = ''; picker.click(); });
    picker.addEventListener('change', async function () {
      var file = picker.files[0];
      if (!file) return;
      root.querySelectorAll('.autofill, .autofill-low').forEach(function (el) { el.classList.remove('autofill', 'autofill-low'); });
      status.className = 'docread-status busy';
      status.textContent = 'Đang đọc chứng từ…';
      button.disabled = true;
      try {
        var fd = new FormData();
        fd.append('kind', opts.kind);
        fd.append('file', file);
        var qr = await readQr(file);
        if (qr) fd.append('qr', qr);
        var meta = document.querySelector('meta[name="csrf-token"]');
        var r = await fetch(opts.url || window.TMS_DOCREAD_URL, { method: 'POST', body: fd, credentials: 'same-origin',
          headers: { Accept: 'application/json', 'X-CSRF-Token': meta ? meta.content : '' } });
        var j = await r.json().catch(function () { return {}; });
        if (!r.ok) throw new Error((j.error && j.error.message) || 'Không đọc được chứng từ');
        var n = 0, low = 0;
        Object.keys(j.fields).forEach(function (k) {
          var tgt = opts.map[k];
          if (!tgt) return;
          var ok = false, el = null;
          if (typeof tgt === 'function') ok = tgt(j.fields[k], j.fields) !== false;
          else { el = root.querySelector(tgt); ok = setVal(el, j.fields[k], (opts.money || []).indexOf(k) >= 0); }
          if (!ok) return;
          n++;
          var weak = (j.confidence || {})[k] === 'low';
          if (weak) low++;
          if (el) { var box = el.closest('label') || el; box.classList.add(weak ? 'autofill-low' : 'autofill'); }
        });
        if (opts.attach && /^(image\/|application\/pdf)/.test(file.type) && window.DataTransfer) {
          try { var dt = new DataTransfer(); Array.prototype.forEach.call(opts.attach.files || [], function (f) { dt.items.add(f); });
            dt.items.add(file); opts.attach.files = dt.files; } catch (e) { /* trình duyệt cũ: tự đính kèm */ }
        }
        if (opts.after) opts.after(j);
        status.className = 'docread-status ok';
        status.innerHTML = '';
        var p = document.createElement('div');
        p.textContent = n ? ('Đã điền ' + n + ' ô từ ' + (SRC[j.source] || 'chứng từ') + '. Kiểm tra lại các ô tô màu trước khi lưu'
          + (low ? ' – ' + low + ' ô màu cam máy chưa chắc chắn.' : '.')) : 'Đọc được chứng từ nhưng không có ô nào khớp form.';
        status.appendChild(p);
        (j.warnings || []).forEach(function (w) { var d = document.createElement('div'); d.className = 'warn'; d.textContent = '⚠ ' + w; status.appendChild(d); });
      } catch (e) {
        status.className = 'docread-status err';
        status.textContent = e.message;
      } finally {
        button.disabled = false;
      }
    });
  };
})();
