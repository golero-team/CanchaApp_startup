/* Service Worker de Golero (PWA instalable, caché inteligente y notificaciones) */

const CACHE_NOMBRE = "golero-v4";
const ARCHIVOS_BASE = [
    "/",
    "/manifest.json",
    "/static/style.css",
    "/static/design.css",
    "/static/theme.js",
    "/static/design.js",
    "/static/pwa.js",
    "/static/lightbox.js",
    "/static/mapa.js",
    "/static/imagenes/logo_golero_claro.png",
    "/static/imagenes/logo_golero_oscuro.png",
    "/static/imagenes/icon-192.png",
    "/static/imagenes/icon-512.png"
];

self.addEventListener("install", function (evento) {
    evento.waitUntil(
        caches.open(CACHE_NOMBRE).then(function (cache) {
            // Si un archivo opcional falta, no bloqueamos la instalación del worker.
            return Promise.all(
                ARCHIVOS_BASE.map(function (ruta) {
                    return cache.add(ruta).catch(function () { return null; });
                })
            );
        })
    );
    self.skipWaiting();
});

self.addEventListener("activate", function (evento) {
    evento.waitUntil(
        caches.keys().then(function (claves) {
            return Promise.all(
                claves
                    .filter(function (clave) { return clave !== CACHE_NOMBRE; })
                    .map(function (clave) { return caches.delete(clave); })
            );
        })
    );
    self.clients.claim();
});

function esNavegacion(requesto) {
    if (requesto.mode === "navigate") return true;
    const acepta = requesto.headers.get("accept") || "";
    return acepta.indexOf("text/html") !== -1;
}

function esEstatico(url) {
    return url.pathname.indexOf("/static/") === 0 ||
        /\.(css|js|json|png|jpe?g|gif|webp|svg|ico|woff2?)$/i.test(url.pathname);
}

self.addEventListener("fetch", function (evento) {
    if (evento.request.method !== "GET") return;

    const url = new URL(evento.request.url);
    // No interceptamos CDNs (Google Fonts, Leaflet, etc.).
    if (url.origin !== self.location.origin) return;

    // 1) NAVEGACIÓN / HTML: Network-First con fallback a caché.
    //    Así los cambios de /administrador, / y /negocio/... se ven de inmediato.
    if (esNavegacion(evento.request) && !esEstatico(url)) {
        evento.respondWith(
            fetch(evento.request).then(function (respuesta) {
                if (respuesta && respuesta.ok && respuesta.type === "basic") {
                    const copia = respuesta.clone();
                    caches.open(CACHE_NOMBRE).then(function (cache) {
                        cache.put(evento.request, copia);
                    });
                }
                return respuesta;
            }).catch(function () {
                return caches.match(evento.request).then(function (enCache) {
                    return enCache || caches.match("/");
                });
            })
        );
        return;
    }

    // 2) ESTÁTICOS (CSS/JS/imágenes): Stale-While-Revalidate.
    if (esEstatico(url)) {
        evento.respondWith(
            caches.match(evento.request).then(function (enCache) {
                const actualizado = fetch(evento.request).then(function (respuesta) {
                    if (respuesta && respuesta.ok && respuesta.type === "basic") {
                        const copia = respuesta.clone();
                        caches.open(CACHE_NOMBRE).then(function (cache) {
                            cache.put(evento.request, copia);
                        });
                    }
                    return respuesta;
                }).catch(function () { return enCache || Response.error(); });
                return enCache || actualizado;
            })
        );
        return;
    }

    // 3) Resto (fetch API): Network-First con fallback a caché.
    evento.respondWith(
        fetch(evento.request).catch(function () { return caches.match(evento.request); })
    );
});

self.addEventListener("notificationclick", function (evento) {
    evento.notification.close();
    const rutaDestino = (evento.notification.data && evento.notification.data.url) || "/";

    evento.waitUntil(
        clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (ventanas) {
            for (let i = 0; i < ventanas.length; i++) {
                const ventana = ventanas[i];
                if ("focus" in ventana) {
                    ventana.navigate(rutaDestino);
                    return ventana.focus();
                }
            }
            if (clients.openWindow) {
                return clients.openWindow(rutaDestino);
            }
        })
    );
});
