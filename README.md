# Módulo 3. Diseñando arquitecturas resilientes

**Autor:** @victorjimenezdev

Diplomado en Arquitectura de Software y Cloud Computing, Pontificia Universidad Javeriana Cali.

El servicio simula una plataforma que retira funciones cuando acumula errores y las recupera por etapas. Puedes probar los tres niveles en tu computadora sin una cuenta de AWS.

[Diagrama, decisiones y tácticas de arquitectura](docs/arquitectura.md)

## Arranque rápido

Requisitos locales: Git, Node.js 24 o posterior y npm. El servidor y las pruebas unitarias usan módulos nativos. Puedes omitir `npm install`. Para las pruebas de carga necesitas k6. Los ejemplos usan una terminal de macOS o Linux.

En la primera terminal, clona el repositorio y comprueba la instalación.

```sh
git clone https://github.com/victorjimenezdev/m3-arquitecturas-resilientes.git
cd m3-arquitecturas-resilientes
node --version
npm test
npm start
```

Cuando aparezca `Listening on http://127.0.0.1:8787/service` deja el proceso abierto. Desde otra terminal, prueba la ruta local con curl.

```sh
curl -i http://127.0.0.1:8787/service \
  -H 'Content-Type: application/json' -d '{"error":false}'
```

Al iniciar el servicio, la respuesta HTTP 200 incluye las tres capacidades simuladas.

```json
{"message":"Nivel 1: OK","features":["transactions","monitoring","analytics"]}
```

Para provocar un fallo intencional, cambia el valor de `error` a `true`.

```sh
curl -i http://127.0.0.1:8787/service \
  -H 'Content-Type: application/json' -d '{"error":true}'
```

El servidor devuelve HTTP 500. Repite la petición hasta completar cinco fallos. En el quinto, `x-served-level` vale 1 y `x-next-level` vale 2. La siguiente petición ya usa el nivel degradado.

## Configuración local

La configuración es opcional. Para cambiar el puerto, copia la plantilla una sola vez en la raíz del repositorio.

```sh
cp -n .env.example .env
```

| Variable | Valor inicial | Uso |
| --- | --- | --- |
| `PORT` | `8787` | Puerto local del servidor y de los clientes de carga. |
| `K6_NO_USAGE_REPORT` | `true` | Desactiva el informe de uso de k6 en las pruebas con npm. |

Los comandos `npm start`, `npm run burst` y `npm run load` leen el mismo archivo `.env`. Las variables ya definidas en la terminal tienen prioridad. Si cambias el puerto, reinicia el servidor y ajusta la dirección de curl. Mantén las credenciales fuera del repositorio.

## Probar la recuperación con k6

Ejecuta los comandos desde la raíz del repositorio. Antes de cada ensayo, detén el servidor con Control+C y vuelve a ejecutar `npm start` en la primera terminal. El reinicio limpia el historial en memoria. Evita otras peticiones durante el ensayo.

En la segunda terminal, comprueba la versión de k6 y ejecuta la prueba corta.

```sh
k6 version
npm run burst
```

La prueba envía 31 solicitudes en seis lotes, con hasta diez en paralelo. Las 99 comprobaciones verifican la respuesta y las transiciones de cada lote. La última petición debe recibir HTTP 200 en el nivel 1.

Reinicia el servidor antes del ensayo de seis minutos. En la segunda terminal, ejecuta el siguiente comando.

```sh
npm run load
```

[load.js](load.js) usa el [escenario local](test/local-load.js) de una petición por segundo. Las solicitudes 91 a 105 provocan fallos. Se esperan 360 solicitudes, 15 respuestas HTTP 500 intencionales y 1.080 comprobaciones correctas. k6 cuenta esos fallos previstos como respuestas esperadas.

| Solicitud | Nivel que responde | Nivel siguiente | Resultado |
| --- | --- | --- | --- |
| 95 | 1 | 2 | El quinto error suspende el análisis. |
| 100 | 2 | 3 | El décimo error suspende el monitoreo. |
| 106 | 3 | 3 | Un éxito aislado conserva el servicio mínimo. |
| 110 | 3 | 2 | Vuelve el monitoreo. |
| 115 | 2 | 1 | Vuelve el análisis. |
| 116 | 1 | 1 | El servicio completo responde con éxito. |

El servidor imprime una línea JSON por operación. Para guardar solo esos registros, usa este comando en lugar de `npm start` al iniciar el servidor.

```sh
node --env-file-if-exists=.env local.mjs > eventos.ndjson
```

Después del ensayo, consulta las transiciones en la segunda terminal.

```sh
grep '"event":"transition"' eventos.ndjson
```

Los dos clientes son ensayos locales del equipo. El repositorio no incluye el script original del docente. El enunciado exige conservar ese archivo sin cambios. La plantilla de este prototipo no se ha desplegado en AWS.

## Código y pruebas

| Archivo | Responsabilidad |
| --- | --- |
| [local.mjs](local.mjs) y [port.mjs](port.mjs) | Servidor HTTP, estado en memoria y puerto local. |
| [src/gateway.mjs](src/gateway.mjs) | Validación, elección del servicio y registro de la respuesta. |
| [src/health.mjs](src/health.mjs) | Ventana de errores, recuperación y escritura por versión. |
| [src/services.mjs](src/services.mjs) | Funciones de los niveles completo, degradado y mínimo. |
| [src/aws.mjs](src/aws.mjs) y [template.yaml](template.yaml) | Adaptador de AWS y definición de los recursos. |
| [test/](test/) | Pruebas unitarias y escenarios de k6. |

`npm run check` revisa la sintaxis y ejecuta las pruebas unitarias. Para ejecutar solo estas pruebas, usa `npm test`.

## Generar el ZIP de Lambda

Con Bash, zip y unzip disponibles, ejecuta estos comandos desde la raíz.

```sh
npm run build:lambda
unzip -l dist/m3-lambda.zip
```

El [script de empaquetado](scripts/build_lambda_zip.sh) crea un ZIP nuevo con `aws.mjs`, `gateway.mjs`, `health.mjs` y `services.mjs` en la raíz. Excluye la configuración local, los registros y las pruebas. El ZIP contiene únicamente el código de las funciones.

## Preparar AWS

La [guía de arquitectura](docs/arquitectura.md#preparar-el-entorno-de-aws) explica la plantilla de AWS SAM, los permisos, los puntos de entrada y la validación previa al despliegue. El servidor local usa memoria. AWS usa DynamoDB y requiere solicitudes firmadas.

## Si algo falla

| Síntoma | Qué comprobar |
| --- | --- |
| `EADDRINUSE` | Detén el servidor anterior o elige otro puerto en `.env`. |
| HTTP 400 | Usa un booleano JSON como `false`. El texto `"false"` es inválido. |
| HTTP 404 en local | Comprueba el método `POST` y la ruta `/service`. |
| k6 no conecta | Verifica que el servidor esté activo y que ambas terminales usen el mismo puerto. |
| Cambios de nivel fuera de secuencia | Reinicia el servidor y ejecuta un único escenario sin enviar otras peticiones. |
