/* Resolve the theme before paint. Storage is optional (private browsing). */
(function () {
    const system = window.matchMedia('(prefers-color-scheme: dark)');
    let preference;
    try { preference = localStorage.getItem('rm-theme'); } catch (_) { /* System default. */ }
    function apply(theme) {
        document.documentElement.dataset.theme = theme;
        const meta = document.querySelector('meta[name="theme-color"]');
        if (meta) meta.content = theme === 'dark' ? '#1B1D1F' : '#EEEAE2';
        const toggle = document.getElementById('themeToggle');
        if (toggle) {
            toggle.hidden = false;
            toggle.setAttribute('aria-label', theme === 'dark' ? 'Activar modo claro' : 'Activar modo oscuro');
            toggle.title = toggle.getAttribute('aria-label');
            toggle.setAttribute('aria-pressed', String(theme === 'dark'));
        }
    }
    apply(preference === 'light' || preference === 'dark' ? preference : system.matches ? 'dark' : 'light');
    system.addEventListener('change', () => {
        if (!preference) apply(system.matches ? 'dark' : 'light');
    });
    document.addEventListener('DOMContentLoaded', () => {
        apply(document.documentElement.dataset.theme);
        document.getElementById('themeToggle')?.addEventListener('click', () => {
            preference = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
            apply(preference);
            try { localStorage.setItem('rm-theme', preference); } catch (_) { /* Keep in memory. */ }
        });
    });
})();
