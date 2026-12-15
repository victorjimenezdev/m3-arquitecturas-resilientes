# Por qué degradar el servicio por etapas

En Sistemas UltraSeguros S.A. el cliente necesita saber si su solicitud produjo un resultado, incluso cuando falla el análisis. Priorizamos la disponibilidad de una respuesta útil. La prueba distingue un comprobante, una respuesta mínima y un fallo explícito. El comprobante identifica el contenido del mensaje. La práctica no ejecuta transacciones financieras.

## Recorrido de una solicitud

```mermaid
flowchart TD
    C[Cliente con firma SigV4] --> G[API Gateway HTTP API]
    G --> R[Enrutador Python]
    R <-->|Nivel y versión| D[(DynamoDB)]
    R -->|Nivel 1| F[Lambda completa]
    R -->|Nivel 2| L[Lambda degradada]
    R -->|Nivel 3| M[Lambda mínima]
    R -->|Eventos y métricas| W[CloudWatch]
```

API Gateway recibe `POST /prod/service-api` y valida la firma de AWS, llamada SigV4. El enrutador Python en AWS Lambda lee el nivel y llama de forma síncrona a un único servicio. Después registra el resultado y calcula el nivel siguiente. Así, el quinto error lo atiende el nivel 1. La petición siguiente ya encuentra el nivel 2 si nadie más modificó el estado.

| Nivel | Con éxito, HTTP 200 | Con fallo inyectado, HTTP 500 |
| --- | --- | --- |
| 1. Completo | Comprobante, longitud y frecuencia de caracteres | Nivel 1: Operación Fallida |
| 2. Degradado | Solo comprobante | Nivel 2: Operación Limitada |
| 3. Mínimo | Nivel 3: Operación al mínimo | Nivel 3: Sistema bajo mantenimiento, intente más tarde |

## Decisiones y alternativas

* Cada nivel tiene su propia función Python. El mínimo puede contestar sin ejecutar las funciones superiores. La separación agrega una llamada remota y puede aumentar la latencia de la primera petición.
* Una alarma que cambie la configuración de API Gateway dependería del ciclo de evaluación y del tiempo de propagación. El enrutador decide en cada solicitud. CloudWatch se ocupa de la observación.
* DynamoDB comparte el estado entre instancias. Un contador en memoria podría repartir cinco fallos entre dos procesos y ocultar el umbral. La lectura es consistente. Una escritura condicional impide sobrescribir una versión posterior.
* [CloudFormation incluye el código de Lambda](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-lambda-function-code.html) en la plantilla. El equipo puede reproducir la infraestructura desde el repositorio sin distribuir credenciales.

## Cuándo cambia el nivel

El reto fija los umbrales de cinco y diez fallos. Elegimos una ventana móvil de 60 segundos para que una ráfaga que cruza el cambio de minuto siga contando. Cada resultado elimina los fallos con 60 segundos de antigüedad o más. Cinco fallos activan el nivel 2 y diez activan el nivel 3.

Elegimos cinco éxitos consecutivos para evitar que una sola respuesta revierta la degradación. Para pasar de 3 a 2 también debe haber menos de diez fallos vigentes. Para pasar de 2 a 1 se requieren otros cinco éxitos y menos de cinco fallos vigentes. Un fallo reinicia la racha. Los éxitos cuentan incluso mientras expiran los errores. La inactividad no cambia el nivel por sí sola.

Una respuesta sana del servicio mínimo solo prueba esa ruta. Si el servicio superior sigue caído, la recuperación puede revertirse. Una extensión para producción sería sondear el nivel superior antes de restituirlo.

## Qué ocurre si falla la infraestructura

Un cuerpo inválido recibe 400 sin alterar el estado. Un fallo de invocación devuelve 502 y suma un fallo si se puede guardar el resultado. En un conflicto de versión se vuelve a leer el estado y se reintenta la escritura hasta seis veces. El enrutador nunca repite la invocación en ese ciclo. Una petición en curso puede haber usado el nivel anterior.

Si el estado resulta inaccesible o se agotan los reintentos, el cliente recibe 503. El servicio pudo haber terminado antes del fallo de escritura. Una operación financiera real necesitaría una clave de idempotencia. El registro único limita la concurrencia. La etapa tiene un límite configurado de cinco peticiones por segundo y una ráfaga de diez. La prueba de un solo usuario no mide la capacidad máxima.

## Cómo verificar la demostración

En CloudWatch Logs Insights selecciona `/aws/lambda/javeriana-m3-router` y acota el intervalo a la ejecución. Esta consulta ordena los cambios por versión.

```text
fields @timestamp, version, previous, served, Level, errors_60s, successes, status, request_id
| filter event = "transition"
| sort version asc
```

Para comprobar los totales y separar un fallo inducido de una dependencia caída, ejecuta esta consulta en el mismo intervalo.

```text
filter event = "request" or event = "transition" or event = "state_failure"
| stats count(*) as total, sum(Failures) as fallos, sum(Transitions) as cambios, pct(Latency, 95) as p95_ms by served, injected, unavailable, status
```

El enrutador escribe [métricas en formato EMF](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html) bajo `Javeriana/M3`, con dimensión `Stack`. Usa la suma para `Requests`, `Failures`, `Transitions` y `StateFailures`. Consulta `Level` por evento para conocer el orden. `Latency` mide el trabajo del enrutador y excluye el trayecto del cliente. Los grupos guardan siete días de registros.

Para demostrar la recuperación, busca ambos mensajes del nivel mínimo en la traza del cliente. Comprueba después un regreso de 3 a 2, otro de 2 a 1 y una respuesta completa HTTP 200. Busca el campo `id` en `build/aws.ndjson`, la traza que genera `lab.py` con el comando del README. Su valor viene de `x-request-id` y corresponde a `request_id` en CloudWatch. Oculta los datos de cuenta durante la grabación.
