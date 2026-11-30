# Antijira · MongoDB

Aplicación Python nativa con interfaz HTML, Bootstrap y JavaScript. **MongoDB es el almacén principal** para el registro, tablero, cronograma y edición. La aplicación ya no lee ni escribe tareas en Google Sheets durante su uso normal.

Se conservan la configuración de personas y estados, las categorías Desarrollo/Errores, la prioridad numérica decimal y las reglas actuales de planificación. No se requiere instalar MongoDB localmente si utilizas Atlas o un servidor existente.

## Acceso y administrador permanente

Después de configurar MongoDB, prepara la base y crea una única vez el administrador permanente:

```powershell
python app.py --init-db
python app.py --init-admin
```

El usuario inicial es `admin`; la contraseña se solicita de forma privada en la terminal y no se muestra ni se guarda en texto plano. El administrador permanente puede crear usuarios y administradores desde **Usuarios y auditoría**. La aplicación registra inicios y cierres de sesión, intentos fallidos, creación de usuarios, creación de tareas y modificaciones con el usuario responsable.

Las sesiones duran 12 horas. Cinco intentos fallidos bloquean temporalmente la cuenta durante 15 minutos.

## Conectar a Atlas o al servidor existente

Base de datos acordada: **antijira**.

1. En Atlas, usa **Connect → Drivers → Python** para obtener la URI.
2. Utiliza un usuario de base de datos con permiso `readWrite` sobre `antijira`. No es la cuenta de acceso al panel de Atlas.
3. Autoriza la IP del equipo que ejecuta Python en la lista de acceso de red de Atlas.
4. Copia `config/mongodb.example.json` a `config/mongodb.json` y reemplaza la URI. No guardes la contraseña en el código ni la envíes al navegador.

```json
{
  "uri": "mongodb+srv://USUARIO:CLAVE@TU_CLUSTER.mongodb.net/?retryWrites=true&w=majority",
  "database": "antijira",
  "timeout_ms": 5000
}
```

Para un servidor propio se admite también `mongodb://...` con sus opciones de autenticación y TLS. Usa la URI suministrada por tu administrador. Los caracteres especiales de usuario y contraseña deben estar codificados para URL.

Como alternativa, configura `ANTIJIRA_MONGODB_URI` y opcionalmente `ANTIJIRA_MONGODB_DATABASE` en el entorno del proceso. Las variables prevalecen sobre el JSON. No hay almacenamiento local alternativo si MongoDB no está disponible: la interfaz muestra el error de conexión.

El archivo privado está excluido de Git y el servidor Python no expone rutas de configuración. Como el proyecto reside en `htdocs`, conserva la denegación de acceso de Apache mediante el `.htaccess` existente o la configuración del VirtualHost; usa la variable de entorno si no quieres alojar una URI privada en esa carpeta.

## Instalar y ejecutar

PowerShell:

```powershell
cd C:\xampp\htdocs\contoda\Antijira
# Solo si todavía no existe el entorno:
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config\mongodb.example.json config\mongodb.json
# Edita mongodb.json con tu conexión real antes de continuar.
.\.venv\Scripts\python.exe app.py --init-db
.\.venv\Scripts\python.exe app.py
```

No copies el ejemplo sobre una configuración privada que ya hayas completado. Abre **http://127.0.0.1:8085**. Si hay una versión anterior ejecutándose, detenla primero con Ctrl+C y vuelve a iniciarla.

`--init-db` comprueba la conexión y crea índices y contadores sin borrar tareas. Estos también se preparan en la primera operación de la aplicación. El driver oficial es PyMongo. No se necesita Apache ni MySQL.

## Categorías y parámetros

- `config/categories.json`: identificador, nombre, prefijo y cantidad mínima de dígitos por categoría.
- `config/parameters.json`: tus personas, estados, complejidades y demás parámetros existentes.
- `config/mongodb.json`: conexión privada; nunca se devuelve en `/api/config`.

Para agregar una categoría, agrega un elemento con identificador y prefijo únicos:

```json
{"id":"mejoras","name":"Mejoras","code_prefix":"MJ-","code_digits":3}
```

Pulsa Actualizar en la interfaz. Las categorías comparten una colección y se diferencian por el campo `category`; ya no corresponden a pestañas. Conserva identificadores y prefijos una vez utilizados. Retirar una categoría de la configuración no elimina sus tareas; pueden reasignarse a una categoría activa.

El código de proyectos se configura en `config/parameters.json` mediante `project_code_prefix` y `project_code_digits`. La configuración inicial genera `PR-001`, `PR-002`, etc., con una secuencia independiente de DS y ER.

## Proyectos

Los proyectos son agrupadores independientes y no consumen tiempo en la planificación. Cada uno tiene nombre, descripción y un único responsable. Las tareas continúan ordenándose globalmente por responsable y prioridad, aunque pertenezcan a distintos proyectos o no tengan proyecto.

Una tarea puede pertenecer como máximo a un proyecto. La pantalla **Proyectos** permite crear y editar proyectos, consultar su avance, crear una tarea vinculada, asociar una tarea existente compatible y desvincularla sin eliminarla. La asociación se puede iniciar tanto desde la edición de una tarea como desde el detalle de un proyecto; en ambos casos se usa una búsqueda por código o nombre, no un selector con la colección completa. El vínculo utiliza el identificador interno de MongoDB y no cambia el código, categoría, prioridad, fechas o historial de la tarea.

El estado, avance y fechas del proyecto se calculan desde sus tareas:

- **Pendiente**: ninguna tarea ha iniciado, incluidos los proyectos vacíos.
- **En curso**: existe actividad y todavía quedan tareas sin terminar.
- **Terminado**: todas las tareas están terminadas.
- Avance: tareas terminadas dividido entre el total de tareas.
- Fechas planeadas: primera fecha de inicio y última fecha final entre sus tareas.
- Fechas reales: primer inicio real y última finalización real, esta última solo cuando todas terminaron.

El responsable de una tarea vinculada debe coincidir con el del proyecto. Para cambiar uno de los responsables primero deben desvincularse las tareas correspondientes. Crear, editar, asociar y desvincular genera registros de auditoría.

El cronograma muestra una franja global azul desde el primer inicio planeado hasta la última entrega planeada del proyecto. La franja es informativa, no ocupa un carril ni genera una planificación adicional. Las estadísticas resumen por responsable proyectos pendientes, en curso y terminados, tareas vinculadas y días estimados acumulados.

## Relación entre errores y desarrollos

Las tareas de categoría **Error** pueden registrar opcionalmente un único desarrollo de origen. El formulario permite buscarlo por código o nombre; los errores antiguos siguen siendo válidos sin esta relación. Un desarrollo puede tener múltiples errores asociados y, al editarlo, se muestran enlaces para navegar a cada uno. La relación usa el identificador interno, no copia el proyecto y no modifica responsable, prioridad, estado, fechas ni planificación.

Cada cambio conserva en el historial y la auditoría el usuario, la fecha y los identificadores anterior y nuevo. MongoDB valida que el origen exista y pertenezca a la categoría **Desarrollo**. Un desarrollo con errores relacionados no puede cambiar de categoría mientras conserve esas relaciones.

La vista **Calidad** separa al responsable del desarrollo del responsable asignado a corregir el error. Presenta desarrollos y errores por responsable, desarrollos con errores, errores pendientes y terminados, errores sin origen conocido y la tasa de errores registrados por desarrollo. Estos datos describen relaciones registradas; no representan una medición absoluta de defectos ni atribuyen culpabilidad automáticamente.

## Explorador y disponibilidad de archivos

La vista **Archivos** consulta un catálogo externo de solo lectura, construye el árbol de carpetas a partir del contrato real `name`, `path` y `type`, permite buscar por nombre o ruta y muestra cada archivo como disponible, pendiente o en uso. Antijira no descarga el contenido del archivo.

Actualmente `config/file_explorer.json` usa temporalmente `source_file: path_example.json`, por lo que el explorador funciona sin conexión externa con la respuesta real guardada. Para producción se reemplaza `source_file` por `endpoint`, tiempo de espera y, si aplica, encabezados de autenticación; también se puede definir `ANTIJIRA_FILE_ENDPOINT`. El archivo privado está ignorado por Git. Una respuesta inválida, duplicada, insegura o inaccesible se presenta como un error controlado.

Desde el explorador se busca una tarea existente, se seleccionan rutas y se pueden asociar o solicitar. Las asociaciones conservan tarea, ruta normalizada, nombre, usuario y fecha. Las reclamaciones usan la ruta completa como identificador único, por lo que una solicitud pendiente o una ocupación impide otra incompatible incluso ante intentos concurrentes.

Todos los usuarios activos distintos del solicitante participan en la aprobación. Cada respuesta queda registrada; un rechazo exige motivo. Con aprobación total los archivos pasan a uso. Después de diez minutos puede aprobarse por excepción únicamente cuando falta exactamente una respuesta, no existen rechazos, el usuario ausente no ocupa las rutas y las reclamaciones siguen siendo compatibles. El evento conserva usuario ausente, solicitud, creación, aprobación, tiempo transcurrido y motivo.

Al pasar una tarea a un estado terminado se liberan sus archivos y se cancelan solicitudes pendientes. Los estados intermedios, incluidos **Por subir** y **Subida** cuando estén configurados, no liberan rutas. La vista también muestra solicitudes, respuestas pendientes, notificaciones y estadísticas de aprobación por usuario.

Los administradores pueden registrar en **Usuarios y auditoría** rutas clasificadas como **Solo subida nocturna**. Las rutas se normalizan y se validan contra el catálogo; los archivos no registrados se consideran de subida diurna. La clasificación se muestra en el explorador y es únicamente informativa: no introduce restricciones por hora. Agregar o quitar una ruta queda registrado en la auditoría.

Cuando una tarea está en **Por subir** y conserva archivos aprobados en uso, la vista **Archivos** permite crear una solicitud de subida explícita. La solicitud congela tarea, responsable, rutas, clasificación diurna/nocturna, comentarios, SQL escrito y, opcionalmente, un adjunto `.sql` de máximo 512 KB. El contenido SQL se almacena en MongoDB, solo se entrega a usuarios autenticados y nunca se ejecuta. Una tarea no puede tener dos solicitudes pendientes.

Las solicitudes se consultan en una vista compartida con filtros por tarea, responsable y clasificación, separando visualmente subidas diurnas y nocturnas. La lista no carga el contenido SQL; este se obtiene únicamente al abrir el detalle, desde donde puede copiarse.

Desde el detalle también puede generarse y copiarse el procedimiento SCP, sin ejecutarlo. La configuración local `config/file_transfer.json` define ejecutable, archivo de identidad, origen, usuario, servidor y destino; `config/file_transfer.example.json` sirve como plantilla y el archivo real no se versiona. Para cada ruta guardada en la solicitud se genera un comando desde `/var/www/pre` hacia el mismo directorio relativo bajo `/var/www/html`. Antijira nunca lee ni expone el contenido de la llave privada. Cada generación queda registrada en la auditoría.

El estado **SUBIDA** forma parte del flujo entre **POR SUBIR** y **TERMINADO**. Solo un administrador puede confirmar una solicitud pendiente o marcar una tarea como Subida. La confirmación registra administrador y fecha, conserva su historial y cambia la tarea mediante el control de revisión vigente. Este cambio no establece la fecha real de finalización ni libera los archivos; la liberación sigue ocurriendo únicamente al pasar la tarea a **TERMINADO**.

Las notificaciones se almacenan en MongoDB por destinatario. La campana muestra hasta 50 avisos recientes, el contador de no leídos y el estado actual de la acción. Las solicitudes de disponibilidad avisan a quienes deben responder y comunican al solicitante su aprobación o rechazo; las solicitudes de subida avisan a todos los administradores activos. Abrir un aviso lleva directamente a la solicitud en **Archivos** y lo marca como leído, pero nunca elimina la acción pendiente. El usuario puede habilitar avisos del navegador; si no concede permiso, la campana y el módulo de Archivos continúan disponibles.

Las cuentas pueden asociarse a uno de los responsables configurados. Un usuario común solo puede buscar tareas, asociar archivos y crear solicitudes de disponibilidad o subida para ese responsable; los administradores pueden operar sobre todas. Para usuarios antiguos sin asociación explícita se intenta una coincidencia normalizada entre el nombre de usuario y el responsable.

El módulo de Archivos separa **Pendientes**, **Historial** y **Mis usos activos**. Los usos activos se agrupan por tarea y permiten seleccionarla directamente para asociar más archivos o iniciar la solicitud de subida. Al abrir una solicitud de subida el comando SCP se genera automáticamente, se ofrece con un botón compacto de copia y la confirmación administrativa aparece al final del modal.

## Persistencia y concurrencia

Colecciones de `antijira`:

- `tasks`: documentos de tareas, categoría, código, prioridad Decimal128, duración, fechas, descripción, requerimiento, tiempo muerto, revisión e historial por usuario.
- `projects`: datos propios del proyecto, responsable, código independiente, revisión e historial. Sus fechas, estado y avance se derivan de tareas.
- `users`: usuarios con contraseña derivada mediante scrypt y roles `user` o `admin`.
- `sessions`: sesiones temporales con el token almacenado como hash y vencimiento automático.
- `audit`: registro consultable por administradores de las acciones y su responsable.
- `counters`: consecutivo independiente por categoría y contador global de identificadores.

El identificador permanece estable incluso al cambiar de categoría. El campo API `row` se conserva por compatibilidad con la interfaz, pero ahora representa ese identificador y no una fila de Excel.

Las vistas ordenan la prioridad numérica de mayor a menor. Solo se cargan las 10 tareas terminadas más recientes, junto con todas las tareas activas. El indicador violeta identifica las tareas marcadas como **Tiempo muerto**.

Al crear una tarea o cambiar su prioridad, responsable, inicio o duración, Antijira reprograma las tareas activas que le siguen al mismo responsable. La cola se ordena de mayor a menor prioridad y, en caso de empate, por antigüedad. Cada tarea posterior comienza el siguiente día laboral después de la entrega anterior; se excluyen sábados, domingos y festivos oficiales de Colombia. Las tareas terminadas y las fechas reales permanecen intactas. Cada movimiento automático queda registrado en el historial y en la auditoría.

El cronograma agrupa las tareas por responsable. Normalmente utiliza un solo carril y abre un segundo únicamente cuando hay intervalos superpuestos; nunca muestra más de dos. Los días laborales, fines de semana y festivos colombianos tienen fondos distintos.

Los filtros de responsable, estado y prioridad aceptan varias selecciones mediante casillas. El cronograma permite indicar libremente las fechas **Desde** y **Hasta**, o aplicar los periodos sugeridos de semana, mes y trimestre. Las flechas desplazan el intervalo completo anterior o siguiente.

Los filtros múltiples aparecen inicialmente con todos los valores seleccionados y cada lista incluye **Seleccionar todos** y **Borrar todos**. Las tareas marcadas como **Tiempo muerto** conservan sus propias fechas, pero se excluyen de la cadena automática: no consumen días ni desplazan las tareas posteriores.

Las fechas reales se registran automáticamente cuando un usuario cambia la tarea a un estado iniciado o terminado. Solo los administradores pueden corregir manualmente el inicio real y la finalización real; esta regla se valida en el servidor además de bloquear los campos en la interfaz.

Cada tarea admite hasta 25 adjuntos mediante enlaces. Cada adjunto requiere un nombre y una dirección completa `http://` o `https://`; los enlaces guardados pueden abrirse desde la edición de la tarea y su cantidad se muestra en el tablero y la tabla.

Los consecutivos se asignan mediante incrementos atómicos en MongoDB y un índice único protege los códigos. Una actualización exige la revisión vigente: si alguien ya modificó la tarea, devuelve conflicto 409 sin sobrescribirla. El cambio de categoría y código actualiza un único documento de forma atómica. No requiere un conjunto de réplicas para transacciones de varios documentos.

Puede haber saltos en la numeración si se reservó un número y luego falló la operación o hubo un conflicto. Los números no se reutilizan. Todas las instancias deben usar la misma configuración de categorías.

Una pérdida de conexión puede dejar incierto el resultado de una escritura. Revisa el tablero antes de repetir el registro. La asignación de códigos únicos no equivale a deduplicar dos envíos independientes del mismo formulario.

## Importación opcional desde Google Sheets

La hoja original y su configuración se conservan. **Nada se importa automáticamente** al arrancar el servidor.

Instala las dependencias opcionales de migración y comprueba:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-migration.txt
.\.venv\Scripts\python.exe migrate_sheets.py
```

Sin `--apply`, el comando consulta la hoja, comprueba duplicados y muestra el número de tareas pendientes. Puede preparar índices y contadores en MongoDB, pero no inserta tareas. Después, para importar:

```powershell
.\.venv\Scripts\python.exe migrate_sheets.py --apply
```

Se usa la configuración Google existente en `config/google_sheets.json`. Los identificadores de sus categorías deben existir en `config/categories.json`.

- Conserva códigos existentes, nombres, estados, prioridad y fechas.
- Guarda los encabezados y valores originales de cada fila en `legacy`, incluyendo columnas adicionales y tiempos históricos.
- Asigna un código a tareas antiguas sin código, después del máximo de su categoría.
- No interpreta horas antiguas como días ni recalcula fechas históricas.
- Rechaza códigos duplicados o incompatibles antes de insertar tareas.
- No modifica ni elimina datos en Google Sheets ni sobrescribe tareas existentes en MongoDB.
- Repetir la importación omite filas ya importadas. La identidad de origen incluye documento, pestaña y número de fila: no reordenes ni muevas filas del origen entre reintentos.
- Una importación interrumpida puede quedar parcial; vuelve a ejecutar el mismo comando para continuar. Se recomienda realizarla antes de comenzar a registrar tareas nuevas en MongoDB.

`antijira/sheets.py` y el servicio anterior quedan como adaptadores de compatibilidad para la importación y sus pruebas. `app.py` utiliza exclusivamente `MongoTaskService` y `MongoStore`.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
node --check static/app.js
```

Las pruebas nuevas usan `mongomock` solo como doble de MongoDB; nunca es un backend de la aplicación. Verifican persistencia en el repositorio simulado, 80 creaciones concurrentes, códigos independientes, prioridad decimal, control de revisión, traslado de categoría e importación idempotente. No sustituyen una prueba de integración contra Atlas; para comprobar conectividad y permisos reales utiliza `app.py --init-db` después de configurar la URI.

## Archivos principales

- `antijira/mongodb.py`: conexión, índices, contadores, persistencia, control de versión e importación.
- `antijira/mongo_service.py`: casos de uso con las validaciones actuales.
- `antijira/project_service.py`: reglas, relaciones y cálculos derivados de proyectos.
- `antijira/domain.py` y `antijira/calendar_co.py`: reglas del modelo y calendario.
- `app.py`: servidor HTTP y API.
- `migrate_sheets.py`: importación opcional desde Sheets.
- `templates/` y `static/`: interfaz de tareas, proyectos, tabla, cronograma, acceso y auditoría.
- `tests/test_mongodb.py`: pruebas del nuevo repositorio.

La aplicación incorpora autenticación por usuario y contraseña, sesiones, CSRF, roles y auditoría. Para acceso remoto público se requiere además un despliegue HTTPS correctamente configurado.

Referencias: [conexión de aplicaciones a Atlas](https://www.mongodb.com/docs/atlas/driver-connection/), [atomicidad de MongoDB](https://www.mongodb.com/docs/manual/core/write-operations-atomicity/) y [documentación de PyMongo](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/).
