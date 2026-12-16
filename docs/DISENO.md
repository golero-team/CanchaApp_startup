# Sistema visual de Ready Match

La interfaz adapta la composición de la referencia BIO CWT a las pantallas
existentes de reservas: espacio entre secciones, titulares con jerarquía,
superficies redondeadas y botones cápsula. La tipografía existente, Plus Jakarta
Sans, se mantiene para conservar la identidad y evitar cargar familias adicionales.

## Archivos

- `static/design.css`: paleta semántica, componentes y adaptación móvil/escritorio.
- `static/theme.js`: tema del sistema y selección persistente en `rm-theme`.
- `static/design.js`: entrada breve de letras y aparición sutil de secciones.
- `templates/partials/page_heading.html`: encabezados de los paneles existentes.

## Jerarquía

- Verde: reservar, confirmar, guardar y crear.
- Carbón o contorno: acciones secundarias y navegación.
- Coral: pendiente; celeste: información; verde suave: disponibilidad y pagos.
- Acciones destructivas: tratamiento de error, nunca el mismo énfasis que guardar.
- Las herramientas de reserva fija y bloqueo masivo están agrupadas en la agenda.
- Los formularios conservan sus campos, nombres, destinos y validaciones.

## Adaptación y accesibilidad

El tema inicial sigue el sistema operativo. El botón de la cabecera alterna claro
y oscuro; funciona también cuando el navegador no permite almacenamiento local.
Las páginas usan un ancho máximo de 1240 px, tarjetas flexibles y navegación fija
al alcance del pulgar. En escritorio la navegación se presenta como una barra
flotante compacta. Las tablas de agenda mantienen desplazamiento horizontal local.

Los controles principales tienen al menos 44 px de altura, foco visible y etiquetas.
Los paneles modales conservan el foco, se cierran con Escape y devuelven el foco
al control que los abrió. El enlace inicial permite saltar al contenido.

La entrada de letras se ejecuta una sola vez (750 ms), mantiene el texto accesible
y no utiliza destellos. `prefers-reduced-motion` desactiva las animaciones. Sin
JavaScript, los títulos y el contenido siguen visibles.
