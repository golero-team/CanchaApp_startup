/* Mapa unificado de Golero: Leaflet + fondo vectorial por tema (con respaldo OSM).
 * Se usa en Inicio, Canchas (vista mapa) y en el detalle del negocio.
 * - No pide geolocalización al cargar: solo con el botón o si la persona ya aceptó antes.
 * - Si no hay ubicación, permite elegir ciudad y recuerda la última elección.
 */
(function () {
    'use strict';

    const CLAVE_UBICACION = 'golero-ubicacion';   // 'aceptada' | 'rechazada'
    const CLAVE_CIUDAD = 'golero-ciudad';
    const CENTRO_DEFECTO = [4.6486, -74.0817];

    function leerClave(clave) {
        try { return window.localStorage.getItem(clave); } catch (_) { return null; }
    }

    function guardarClave(clave, valor) {
        try {
            if (valor) window.localStorage.setItem(clave, valor);
            else window.localStorage.removeItem(clave);
        } catch (_) { /* Navegación privada: se mantiene solo en memoria. */ }
    }

    function haversine(lat1, lng1, lat2, lng2) {
        const R = 6371;
        const dLat = (lat2 - lat1) * Math.PI / 180;
        const dLng = (lng2 - lng1) * Math.PI / 180;
        const a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
            Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
            Math.sin(dLng / 2) * Math.sin(dLng / 2);
        return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    }

    function coordenadaValida(punto) {
        if (!punto) return false;
        const lat = Number(punto.latitud);
        const lng = Number(punto.longitud);
        return punto.latitud !== null && punto.longitud !== null &&
            Number.isFinite(lat) && Number.isFinite(lng) &&
            Math.abs(lat) <= 90 && Math.abs(lng) <= 180;
    }

    function crear(opciones) {
        const opts = Object.assign({
            contenedor: null,
            selectorCiudad: null,
            botonUbicacion: null,
            estado: null,
            puntos: [],
            radioKm: 10,
            radioMapaKm: 5,
            textoBoton: 'Ver canchas',
            textoBotonCerca: 'Usar mi ubicación',
            ciudadInicial: '',
            permitirUbicacion: true,
            centroDefecto: CENTRO_DEFECTO,
            alUbicar: null,
            alErrorUbicacion: null,
            alAbrirPunto: null,
            alCerrarPunto: null,
            alCambiarCiudad: null,
        }, opciones || {});

        const contenedor = typeof opts.contenedor === 'string'
            ? document.getElementById(opts.contenedor) : opts.contenedor;
        const selectorCiudad = typeof opts.selectorCiudad === 'string'
            ? document.getElementById(opts.selectorCiudad) : opts.selectorCiudad;
        const botonUbicacion = typeof opts.botonUbicacion === 'string'
            ? document.getElementById(opts.botonUbicacion) : opts.botonUbicacion;
        const estado = typeof opts.estado === 'string'
            ? document.getElementById(opts.estado) : opts.estado;

        const controladorVacio = {
            mapa: null, ubicar() {}, enfocarPunto() { return false; },
            marcarPunto() {}, seleccionarCiudad() {}, verTodas() {},
            redimensionar() {}, obtenerUbicacion() { return null; },
        };

        if (!contenedor) return controladorVacio;
        if (!window.L) {
            contenedor.hidden = true;
            if (estado) estado.textContent = 'No se pudo cargar el mapa.';
            return controladorVacio;
        }

        const todos = (opts.puntos || []).filter(coordenadaValida);
        let mapa = null;
        let marcadores = {};
        let ubicacion = null;
        let marcaUsuario = null;
        let circuloPrecision = null;
        let cajaUsuario = null;
        let ciudadActiva = '';
        let explorando = false;
        let buscando = false;

        // ---- Fondo del mapa: estilo limpio (OpenFreeMap, gratis y sin clave) pintado con
        // los colores del tema de Golero. Si el navegador no puede (sin WebGL), se usa OpenStreetMap.
        const ESTILOS_FONDO = {
            claro: 'https://tiles.openfreemap.org/styles/positron',
            oscuro: 'https://tiles.openfreemap.org/styles/dark',
        };
        const ATRIBUCION_FONDO = '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> ' +
            '&copy; <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">OpenMapTiles</a> ' +
            'Datos de <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';
        const estilosDescargados = {};
        let capaFondo = null;

        const temaOscuro = () => document.documentElement.getAttribute('data-theme') === 'dark';

        function coloresTema() {
            const css = getComputedStyle(document.documentElement);
            const v = (nombre, respaldo) => css.getPropertyValue(nombre).trim() || respaldo;
            const oscuro = temaOscuro();
            return {
                fondo: v('--bg', oscuro ? '#1B1D1F' : '#EEEAE2'),
                via: v('--surface', oscuro ? '#26292C' : '#F8F6F1'),
                edificio: v('--support', oscuro ? '#2B2E31' : '#E4DFD4'),
                borde: v('--border', oscuro ? '#3A3E42' : '#BDB6A7'),
                verde: v('--ok-bg', oscuro ? '#253D2D' : '#D9E9D9'),
                texto: v('--muted', oscuro ? '#B5B2AA' : '#5A5C58'),
                agua: oscuro ? '#1E2B31' : '#CADDE0',
            };
        }

        function pintarEstilo(original) {
            const c = coloresTema();
            const estilo = JSON.parse(JSON.stringify(original));
            estilo.layers.forEach(capa => {
                const id = capa.id.toLowerCase();
                const p = capa.paint = capa.paint || {};
                if (capa.type === 'background') {
                    p['background-color'] = c.fondo;
                } else if (/water|ocean|river|lake/.test(id)) {
                    if (capa.type === 'fill') p['fill-color'] = c.agua;
                    if (capa.type === 'line') p['line-color'] = c.agua;
                } else if (capa.type === 'fill' && /park|grass|wood|forest|pitch|garden|landcover|golf|cemetery/.test(id)) {
                    p['fill-color'] = c.verde;
                } else if (capa.type === 'fill' && /building/.test(id)) {
                    p['fill-color'] = c.edificio;
                    p['fill-outline-color'] = c.borde;
                } else if (capa.type === 'fill' && /landuse|residential|aeroway|industrial/.test(id)) {
                    p['fill-color'] = c.fondo;
                } else if (capa.type === 'line' && /road|highway|street|bridge|tunnel|path|motorway|aeroway/.test(id)) {
                    p['line-color'] = /casing|outline/.test(id) ? c.borde : c.via;
                } else if (capa.type === 'line' && /boundary|admin/.test(id)) {
                    p['line-color'] = c.borde;
                } else if (capa.type === 'symbol') {
                    p['text-color'] = c.texto;
                    p['text-halo-color'] = c.fondo;
                }
            });
            return estilo;
        }

        function fondoRespaldo() {
            if (capaFondo) mapa.removeLayer(capaFondo);
            capaFondo = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
                maxZoom: 19,
                attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
            }).addTo(mapa);
        }

        function ponerFondo() {
            const puedeVector = window.maplibregl && L.maplibreGL &&
                (!maplibregl.supported || maplibregl.supported());
            if (!puedeVector) { fondoRespaldo(); return; }
            const tema = temaOscuro() ? 'oscuro' : 'claro';
            const pedido = estilosDescargados[tema] ||
                (estilosDescargados[tema] = fetch(ESTILOS_FONDO[tema]).then(r => {
                    if (!r.ok) throw new Error('estilo');
                    return r.json();
                }));
            pedido.then(original => {
                const estilo = pintarEstilo(original);
                if (capaFondo && capaFondo.getMaplibreMap) {
                    capaFondo.getMaplibreMap().setStyle(estilo);
                    return;
                }
                if (capaFondo) mapa.removeLayer(capaFondo);
                capaFondo = L.maplibreGL({ style: estilo, attribution: ATRIBUCION_FONDO }).addTo(mapa);
            }).catch(() => {
                delete estilosDescargados[tema];
                fondoRespaldo();
            });
        }

        // Pin Golero con los colores semánticos del tema.
        // Pin verde para las sintéticas; mitad verde y mitad rojo claro si también hay voleibol.
        function pin(punto) {
            const deportes = (punto && punto.deportes || []).map(d => String(d).toLowerCase());
            const voleibol = deportes.some(d => d.includes('voleibol') || d.includes('vóleibol'));
            return L.divIcon({
                className: 'rm-pin ' + (voleibol ? 'rm-pin-mixto' : 'rm-pin-verde'),
                html: '<span></span>',
                iconSize: [18, 18], iconAnchor: [9, 20], popupAnchor: [0, -20],
            });
        }

        // Marcador azul brillante tipo GPS con halo "Tu ubicación".
        function pinUsuario() {
            return L.divIcon({
                className: 'rm-pin-user',
                html: '<span class="rm-pin-user-halo"></span><span class="rm-pin-user-dot"></span>',
                iconSize: [44, 44], iconAnchor: [22, 22],
            });
        }

        function ficha(punto) {
            const contenido = document.createElement('div');
            contenido.className = 'map-ficha';
            const nombre = document.createElement('strong');
            nombre.textContent = punto.nombre || '';
            contenido.append(nombre);
            if (punto.etiqueta) {
                const sub = document.createElement('span');
                sub.className = 'texto-apoyo';
                sub.textContent = punto.etiqueta;
                contenido.append(sub);
            }
            if (ubicacion) {
                const distancia = document.createElement('span');
                distancia.className = 'map-distance';
                distancia.textContent = `A ${haversine(ubicacion[0], ubicacion[1], +punto.latitud, +punto.longitud).toFixed(1)} km de ti`;
                contenido.append(distancia);
            }
            if (punto.url) {
                const enlace = document.createElement('a');
                enlace.className = 'btn btn-primario btn-sm map-cta';
                enlace.href = punto.url;
                enlace.textContent = opts.textoBoton;
                contenido.append(enlace);
            }
            return contenido;
        }

        function puntosPorCiudad() {
            if (!ciudadActiva) return todos;
            return todos.filter(p => String(p.ciudad || '').trim() === ciudadActiva);
        }

        function pintarMarcadores() {
            Object.values(marcadores).forEach(m => mapa.removeLayer(m));
            marcadores = {};
            puntosPorCiudad().forEach(punto => {
                const marcador = L.marker([+punto.latitud, +punto.longitud], {
                    icon: pin(punto), title: punto.nombre, alt: punto.nombre,
                }).addTo(mapa).bindPopup(() => ficha(punto), {
                    maxWidth: 200,
                    autoPanPaddingTopLeft: [12, 60],
                    autoPanPaddingBottomRight: [12, 24],
                });
                const elementoMarcador = marcador.getElement();
                if (elementoMarcador) {
                    elementoMarcador.setAttribute('aria-label', `Ver ficha de ${punto.nombre || 'la cancha'}`);
                }
                marcador.on('popupopen', () => {
                    marcarPunto(punto.id, true);
                    if (opts.alAbrirPunto) opts.alAbrirPunto(punto);
                });
                marcador.on('popupclose', () => {
                    marcarPunto(punto.id, false);
                    if (opts.alCerrarPunto) opts.alCerrarPunto(punto);
                });
                marcadores[punto.id] = marcador;
            });
        }

        function marcarPunto(id, activo) {
            const marcador = marcadores[id];
            if (!marcador) return;
            const elemento = marcador.getElement();
            if (elemento) elemento.classList.toggle('mapa-punto-activo', !!activo);
            marcador.setZIndexOffset(activo ? 500 : 0);
        }

        function ajustarVista() {
            if (!mapa) return;
            mapa.invalidateSize();
            if (explorando) return;
            if (ubicacion && !ciudadActiva && cajaUsuario) {
                mapa.fitBounds(cajaUsuario, {
                    paddingTopLeft: [56, 84], paddingBottomRight: [56, 40], maxZoom: 15, animate: false,
                });
                return;
            }
            const visibles = puntosPorCiudad();
            if (visibles.length) {
                const limites = L.latLngBounds(visibles.map(p => [+p.latitud, +p.longitud]));
                mapa.fitBounds(limites, { padding: [36, 36], maxZoom: 15, animate: false });
            } else {
                mapa.setView(opts.centroDefecto, 12, { animate: false });
            }
        }

        function inicializarCiudades() {
            if (!selectorCiudad) return;
            const ciudades = [...new Set(
                todos.map(p => String(p.ciudad || '').trim()).filter(Boolean)
            )].sort((a, b) => a.localeCompare(b, 'es'));
            selectorCiudad.innerHTML = '';
            const todas = document.createElement('option');
            todas.value = '';
            todas.textContent = 'Todas las ciudades';
            selectorCiudad.append(todas);
            ciudades.forEach(ciudad => {
                const opcion = document.createElement('option');
                opcion.value = ciudad;
                opcion.textContent = ciudad;
                selectorCiudad.append(opcion);
            });
            if (ciudades.length < 2) {
                selectorCiudad.hidden = true;
                ciudadActiva = '';
                return;
            }
            selectorCiudad.hidden = false;
            const guardada = leerClave(CLAVE_CIUDAD) || '';
            const candidata = opts.ciudadInicial || guardada;
            ciudadActiva = ciudades.includes(candidata) ? candidata : '';
            selectorCiudad.value = ciudadActiva;
        }

        function seleccionarCiudad(ciudad, guardar) {
            const valor = ciudad || '';
            ciudadActiva = valor;
            if (guardar !== false) guardarClave(CLAVE_CIUDAD, valor);
            if (selectorCiudad) selectorCiudad.value = valor;
            pintarMarcadores();
            explorando = false;
            ajustarVista();
            if (estado && !ubicacion) {
                estado.textContent = valor
                    ? `Mostrando canchas de ${valor}.`
                    : 'Usa tu ubicación o elige una ciudad para acercar el mapa.';
            }
            if (opts.alCambiarCiudad) opts.alCambiarCiudad(valor);
        }

        function mostrarUbicacion(pos) {
            ubicacion = [pos.coords.latitude, pos.coords.longitude];
            if (marcaUsuario) {
                marcaUsuario.setLatLng(ubicacion);
            } else {
                marcaUsuario = L.marker(ubicacion, {
                    icon: pinUsuario(), zIndexOffset: 1000, title: 'Tu ubicación', alt: 'Tu ubicación', keyboard: false,
                }).addTo(mapa).bindTooltip('Estás aquí', {
                    permanent: true, direction: 'bottom', offset: [0, 14], className: 'rm-pin-user-etiqueta',
                });
            }
            const precision = Math.min(pos.coords.accuracy || 0, 2000);
            if (circuloPrecision) mapa.removeLayer(circuloPrecision);
            circuloPrecision = precision > 30
                ? L.circle(ubicacion, { radius: precision, weight: 1, fillOpacity: 0.08, interactive: false }).addTo(mapa)
                : null;

            // Vista encuadrada en un radio de 5 km alrededor de la persona (la tira usa 10 km).
            // Zoom y arrastre quedan libres para alejarse o moverse.
            cajaUsuario = L.latLng(ubicacion).toBounds(opts.radioMapaKm * 1000 * 2);

            ciudadActiva = '';
            if (selectorCiudad) selectorCiudad.value = '';
            pintarMarcadores();

            const conDistancia = todos.map(p => ({
                id: p.id,
                km: haversine(ubicacion[0], ubicacion[1], +p.latitud, +p.longitud),
            })).sort((a, b) => a.km - b.km);
            const distancias = {};
            conDistancia.forEach(d => { distancias[d.id] = d.km; });
            const cercanas = conDistancia.filter(d => d.km <= opts.radioKm);

            if (estado) {
                if (!conDistancia.length) {
                    estado.textContent = 'Aún no hay canchas con ubicación en el mapa.';
                } else if (cercanas.length) {
                    estado.textContent = cercanas.length === 1
                        ? `Hay 1 cancha a menos de ${opts.radioKm} km de ti.`
                        : `Hay ${cercanas.length} canchas a menos de ${opts.radioKm} km de ti.`;
                } else {
                    estado.textContent = `No hay canchas a menos de ${opts.radioKm} km. Aléjate en el mapa para ver las demás ` +
                        `(la más cercana está a ${conDistancia[0].km.toFixed(1)} km).`;
                }
            }
            explorando = false;
            ajustarVista();
            if (opts.alUbicar) opts.alUbicar(ubicacion, distancias, cercanas);
            if (opts.alCambiarCiudad) opts.alCambiarCiudad('');
        }

        function errorUbicacion(err) {
            if (err && err.code === 1) {
                guardarClave(CLAVE_UBICACION, 'rechazada');
                if (estado) {
                    estado.textContent = ciudadActiva
                        ? `No diste permiso de ubicación. Mostrando canchas de ${ciudadActiva}.`
                        : 'No diste permiso de ubicación. Elige tu ciudad en la lista o activa el permiso desde el candado de la página.';
                }
            } else if (estado) {
                estado.textContent = ciudadActiva
                    ? `No pudimos obtener tu ubicación. Mostrando canchas de ${ciudadActiva}.`
                    : 'No pudimos obtener tu ubicación. Revisa que el GPS esté encendido o elige tu ciudad en la lista.';
            }
            explorando = false;
            ajustarVista();
            if (opts.alErrorUbicacion) opts.alErrorUbicacion(err);
        }

        function ubicar() {
            if (buscando) return;
            if (!navigator.geolocation || !window.isSecureContext) {
                if (estado) estado.textContent = 'Tu navegador no permite usar la ubicación aquí. Elige tu ciudad en la lista.';
                return;
            }
            buscando = true;
            if (botonUbicacion) {
                botonUbicacion.setAttribute('aria-busy', 'true');
                botonUbicacion.textContent = 'Buscando tu ubicación…';
            }
            if (estado) estado.textContent = 'Buscando tu ubicación…';
            navigator.geolocation.getCurrentPosition(pos => {
                buscando = false;
                if (botonUbicacion) {
                    botonUbicacion.removeAttribute('aria-busy');
                    botonUbicacion.textContent = 'Centrar en mí';
                }
                guardarClave(CLAVE_UBICACION, 'aceptada');
                mostrarUbicacion(pos);
            }, err => {
                buscando = false;
                if (botonUbicacion) {
                    botonUbicacion.removeAttribute('aria-busy');
                    botonUbicacion.textContent = opts.textoBotonCerca;
                }
                errorUbicacion(err);
            }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
        }

        function enfocarPunto(id, abrirPopup) {
            let marcador = marcadores[id];
            if (!marcador && ciudadActiva) {
                // El punto estaba oculto por el filtro de ciudad: lo mostramos de nuevo.
                seleccionarCiudad('', false);
                marcador = marcadores[id];
            }
            if (!marcador) return false;
            explorando = true;
            mapa.invalidateSize();
            mapa.setView(marcador.getLatLng(), Math.max(mapa.getZoom(), 15), { animate: true });
            if (abrirPopup !== false) marcador.openPopup();
            return true;
        }

        function verTodas() {
            ciudadActiva = '';
            if (selectorCiudad) selectorCiudad.value = '';
            ubicacion = null;
            if (marcaUsuario) { mapa.removeLayer(marcaUsuario); marcaUsuario = null; }
            if (circuloPrecision) { mapa.removeLayer(circuloPrecision); circuloPrecision = null; }
            cajaUsuario = null;
            if (estado) estado.textContent = 'Usa tu ubicación o elige una ciudad para acercar el mapa.';
            pintarMarcadores();
            explorando = false;
            ajustarVista();
            if (opts.alCambiarCiudad) opts.alCambiarCiudad('');
        }

        mapa = L.map(contenedor, { scrollWheelZoom: false, zoomSnap: 0.5 });
        ponerFondo();
        inicializarCiudades();
        pintarMarcadores();

        mapa.on('dragstart popupopen', () => { explorando = true; });
        contenedor.addEventListener('pointerdown', () => { explorando = true; });
        contenedor.addEventListener('keydown', () => { explorando = true; });
        if (ciudadActiva && opts.alCambiarCiudad) opts.alCambiarCiudad(ciudadActiva);

        if (typeof ResizeObserver !== 'undefined') {
            new ResizeObserver(ajustarVista).observe(contenedor);
        }
        new MutationObserver(() => { if (mapa) ponerFondo(); })
            .observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

        if (selectorCiudad) {
            selectorCiudad.addEventListener('change', () => seleccionarCiudad(selectorCiudad.value));
        }
        if (botonUbicacion) {
            botonUbicacion.hidden = false;
            botonUbicacion.textContent = opts.textoBotonCerca;
            botonUbicacion.addEventListener('click', ubicar);
        }
        if (estado && !estado.textContent.trim() && !ciudadActiva) {
            estado.textContent = 'Usa tu ubicación o elige una ciudad para acercar el mapa.';
        }

        ajustarVista();
        // Solo se pide la ubicación al cargar si la persona ya la aceptó en una visita anterior.
        // Si no, se espera al botón (sin abrir el permiso del navegador de golpe).
        if (opts.permitirUbicacion && leerClave(CLAVE_UBICACION) === 'aceptada') {
            ubicar();
        }

        return {
            mapa,
            ubicar,
            enfocarPunto,
            marcarPunto,
            seleccionarCiudad,
            verTodas,
            redimensionar() { ajustarVista(); },
            obtenerUbicacion() { return ubicacion; },
        };
    }

    window.GoleroMapa = { crear, haversine };
})();
