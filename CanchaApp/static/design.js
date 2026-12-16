/* Progressive enhancement: content stays visible without JavaScript. */
(function () {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    document.querySelectorAll('.nav-item.activo').forEach(link => link.setAttribute('aria-current', 'page'));
    if (reduced.matches) return;

    // A single brief letter decode, without flashing or repeated loops.
    const title = document.querySelector('[data-scramble]');
    if (title) {
        const original = title.innerHTML;
        title.setAttribute('aria-label', title.innerText);
        const visual = document.createElement('span');
        visual.setAttribute('aria-hidden', 'true');
        visual.innerHTML = original;
        title.replaceChildren(visual);
        const walker = document.createTreeWalker(visual, NodeFilter.SHOW_TEXT);
        const nodes = [];
        while (walker.nextNode()) nodes.push([walker.currentNode, walker.currentNode.textContent]);
        const glyphs = '░▒<>/01';
        const start = performance.now();
        let last = 0;
        function frame(now) {
            const progress = Math.min((now - start) / 750, 1);
            if (now - last > 55 || progress === 1 || reduced.matches) {
                nodes.forEach(([node, text]) => {
                    node.textContent = [...text].map((char, i) =>
                        reduced.matches || i < progress * text.length || /\s/.test(char)
                            ? char : glyphs[Math.floor(Math.random() * glyphs.length)]).join('');
                });
                last = now;
            }
            if (progress < 1 && !reduced.matches) requestAnimationFrame(frame);
        }
        requestAnimationFrame(frame);
    }
    if ('IntersectionObserver' in window) {
        const observer = new IntersectionObserver(entries => {
            entries.forEach(entry => {
                if (!entry.isIntersecting) return;
                entry.target.classList.add('reveal-in');
                observer.unobserve(entry.target);
            });
        }, { threshold: 0.06 });
        document.querySelectorAll('.workspace-heading, .seccion-compacta, .grid-kpis-reporte, .selector-cancha-card, .negocio-resumen, .perfil-cabecera').forEach(el => observer.observe(el));
    }
})();
