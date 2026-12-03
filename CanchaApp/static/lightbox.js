/* Lightbox en pantalla completa para galería de fotos (Ready Match). */
(function () {
    var overlay, imgEl, counterEl, prevBtn, nextBtn, closeBtn;
    var galeria = [];
    var idx = 0;

    function build() {
        if (overlay) return;
        overlay = document.createElement('div');
        overlay.className = 'lightbox-overlay';
        overlay.id = 'lightboxOverlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.innerHTML =
            '<button type="button" class="lightbox-close" aria-label="Cerrar">&times;</button>' +
            '<button type="button" class="lightbox-prev" aria-label="Anterior">&#8249;</button>' +
            '<img class="lightbox-img" alt="">' +
            '<button type="button" class="lightbox-next" aria-label="Siguiente">&#8250;</button>' +
            '<div class="lightbox-counter"></div>';
        document.body.appendChild(overlay);
        imgEl = overlay.querySelector('.lightbox-img');
        counterEl = overlay.querySelector('.lightbox-counter');
        prevBtn = overlay.querySelector('.lightbox-prev');
        nextBtn = overlay.querySelector('.lightbox-next');
        closeBtn = overlay.querySelector('.lightbox-close');
        closeBtn.addEventListener('click', close);
        overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
        prevBtn.addEventListener('click', function (e) { e.stopPropagation(); show(idx - 1); });
        nextBtn.addEventListener('click', function (e) { e.stopPropagation(); show(idx + 1); });
        document.addEventListener('keydown', function (e) {
            if (!overlay.classList.contains('visible')) return;
            if (e.key === 'Escape') close();
            else if (e.key === 'ArrowLeft') show(idx - 1);
            else if (e.key === 'ArrowRight') show(idx + 1);
        });
        // soporte táctil
        var tx = 0;
        overlay.addEventListener('touchstart', function (e) { tx = e.changedTouches[0].clientX; }, { passive: true });
        overlay.addEventListener('touchend', function (e) {
            var dx = e.changedTouches[0].clientX - tx;
            if (Math.abs(dx) > 50) show(idx + (dx < 0 ? 1 : -1));
        }, { passive: true });
    }

    function show(i) {
        if (!galeria.length) return;
        idx = (i + galeria.length) % galeria.length;
        imgEl.src = galeria[idx];
        counterEl.textContent = (idx + 1) + ' / ' + galeria.length;
        prevBtn.style.display = galeria.length > 1 ? '' : 'none';
        nextBtn.style.display = galeria.length > 1 ? '' : 'none';
    }

    function open(lista, i) {
        build();
        galeria = lista || [];
        overlay.classList.add('visible');
        document.body.style.overflow = 'hidden';
        show(i || 0);
    }

    function close() {
        if (!overlay) return;
        overlay.classList.remove('visible');
        document.body.style.overflow = '';
    }

    // Recolecta la galería de un elemento: si tiene hermanos con data-gallery agrupados, o atributo data-gallery-set
    function recolectar(el) {
        var setAttr = el.getAttribute('data-gallery-set');
        if (setAttr) { try { return { lista: JSON.parse(setAttr), i: 0 }; } catch (e) {} }
        // agrupar por contenedor común [data-gallery-group] o galería general
        var grupo = el.closest('[data-gallery-group]') || el.closest('.galeria-fotos') || el.closest('.cancha-vitrina-card') || document;
        var els = Array.prototype.slice.call(grupo.querySelectorAll('[data-gallery]'));
        var srcs = els.map(function (x) { return x.getAttribute('data-src') || x.getAttribute('src'); });
        var pos = els.indexOf(el);
        if (pos === -1) { srcs = [el.getAttribute('data-src') || el.getAttribute('src')]; pos = 0; }
        return { lista: srcs, i: Math.max(0, pos) };
    }

    document.addEventListener('click', function (e) {
        var el = e.target.closest && e.target.closest('[data-gallery]');
        if (!el) return;
        // no interceptar botones de formulario dentro
        if (e.target.closest('form') && e.target.tagName === 'BUTTON') return;
        var r = recolectar(el);
        if (r.lista && r.lista.length) { e.preventDefault(); open(r.lista, r.i); }
    });

    window.ReadyMatchLightbox = { open: open, close: close };
})();
