# Arquitectura del servicio resiliente

**Autor:** @victorjimenezdev

La prioridad del diseño es la disponibilidad. Si el análisis falla, la plataforma todavía debe responder a una solicitud de transacción. En este prototipo, cada respuesta exitosa enumera las capacidades disponibles. Las operaciones financieras son simuladas.

[Volver a las instrucciones de ejecución](../README.md)

## Recorrido de una petición

```mermaid
flowchart TD
    Client["Cliente con firma de AWS"] -->|"POST /service"| API["Amazon API Gateway"]
    API --> Router["AWS Lambda: enrutador"]
    Router <-->|"Lee el nivel y guarda el resultado"| Table[("Amazon DynamoDB")]
    Router -->|"Nivel 1"| Full["Lambda: servicio completo"]
    Router -->|"Nivel 2"| Reduced["Lambda: servicio degradado"]
    Router -->|"Nivel 3"| Minimum["Lambda: servicio mínimo"]
    Router -->|"Registros JSON"| Logs["Amazon CloudWatch Logs"]
```

La figura representa el diseño para AWS. En local, [local.mjs](../local.mjs) sustituye la entrada de API Gateway por un servidor HTTP. El proceso guarda el estado en memoria e invoca directamente las mismas funciones de servicio.

1. El enrutador valida el campo booleano `error` y lee el estado actual.
2. Elige una función según el nivel leído. La invocación síncrona permite observar el resultado antes de responder al cliente (Amazon Web Services, s. f.-c).
3. Registra el éxito o el fallo y calcula el siguiente nivel. La respuesta incluye el nivel que atendió y el nivel elegido para las próximas lecturas.

## Decisiones y tácticas

| Decisión | Motivo | Límite |
| --- | --- | --- |
| Una función por nivel | Permite retirar capacidades opcionales de forma progresiva. | Cada petición en AWS añade una invocación remota. |
| Estado compartido | Dos instancias que observan tres y dos fallos deben detectar el quinto entre ambas. | Las escrituras simultáneas compiten por el mismo registro. |
| Ventana de veinte resultados | Los fallos antiguos dejan de afectar al conteo. | Cambiar su tamaño modifica la sensibilidad ante errores dispersos. |
| Cinco éxitos seguidos por etapa | Evita restaurar todas las capacidades tras una respuesta aislada. | La ruta mínima puede responder aunque el análisis siga fallando. |

La ventana y la duración de la racha son decisiones del prototipo. El reto fija los umbrales de cinco y diez fallos.

| Nivel | Capacidades en una respuesta exitosa | Cambio |
| --- | --- | --- |
| 1. Completo | Transacciones, monitoreo y análisis | Con cinco errores pasa a 2. |
| 2. Degradado | Transacciones y monitoreo | Con diez errores pasa a 3. Con cinco éxitos seguidos vuelve a 1. |
| 3. Mínimo | Transacciones | Con cinco éxitos seguidos vuelve a 2. |

Un fallo interrumpe la racha de éxitos. Al recuperar un nivel, el enrutador limpia la ventana. Para comprobar la recuperación completa, verifica que una petición posterior reciba HTTP 200 en el nivel 1.

## Concurrencia y fallos

El adaptador usa una escritura condicional en DynamoDB (Amazon Web Services, s. f.-a). Si otro proceso actualiza la versión, el enrutador vuelve a leer el estado y reintenta guardar únicamente la observación. Así evita repetir la operación del cliente.

| Estado HTTP | Interpretación |
| --- | --- |
| 200 | El servicio elegido respondió con las capacidades activas. |
| 400 | La entrada es inválida y queda fuera del conteo. |
| 500 | El cliente provocó un fallo o el enrutador devolvió el mensaje de mantenimiento del nivel mínimo. |
| 502 | Falló la invocación de un servicio de nivel 1 o 2. |
| 503 | El estado quedó inaccesible o se agotaron los ocho intentos de escritura. |

## Registros y métricas

En los registros JSON, `id` identifica la petición y `version` ordena las observaciones confirmadas. El campo `served` indica el nivel que el enrutador leyó para atender la petición. Los campos `previous` y `next` muestran el estado antes y después de guardar el resultado. Con peticiones simultáneas, `served` puede diferir de `previous`.

El campo `errors` cuenta fallos en la ventana antes de un posible reinicio. El campo `elapsedMs` mide en milisegundos el tiempo del enrutador. Busca `transition` para localizar cambios de nivel y `state_failure` para investigar fallos del estado. La plantilla no configura métricas personalizadas.

## Preparar el entorno de AWS

La [plantilla de AWS SAM](../template.yaml) define una API HTTP, cuatro funciones Lambda con Node.js 24 y una tabla DynamoDB. El adaptador utiliza el SDK de AWS para JavaScript v3 del entorno de Lambda. SAM toma el código de `src/`. Para empaquetar solo las funciones, `npm run build:lambda` genera el archivo `dist/m3-lambda.zip`.

| Recurso | Punto de entrada | Configuración |
| --- | --- | --- |
| Router | `aws.handler` | SAM asigna `TABLE`, `LEVEL_1`, `LEVEL_2` y `LEVEL_3` mediante referencias a los recursos. |
| Full | `services.full` | Recibe el campo `error` del enrutador. |
| Degraded | `services.degraded` | Atiende el nivel 2. |
| Minimum | `services.minimum` | Atiende el nivel 3. |

Para revisar la plantilla necesitas la CLI de AWS SAM y una región configurada. Desde la raíz del repositorio, valida la plantilla y genera la compilación local.

```sh
sam validate --lint --template-file template.yaml
sam build --template-file template.yaml
```

El despliegue crea recursos que pueden generar costos. Solo en una cuenta autorizada, confirma la identidad y la región de destino. Revisa los permisos y el conjunto de cambios antes de aceptar el despliegue guiado.

```sh
aws sts get-caller-identity
sam deploy --guided
```

El rol del enrutador permite leer y escribir en la tabla e invocar las tres funciones. API Gateway requiere autorización IAM (Amazon Web Services, s. f.-b). El cliente necesita permiso `execute-api:Invoke` y debe firmar la petición. El ejemplo de curl del README solo sirve en local.

La plantilla de este prototipo no se ha desplegado en AWS. El enunciado exige conservar intacto el script de k6 del docente. Ese archivo no estaba disponible para la prueba. Por eso se desconoce si utiliza la ruta `/service`, el cuerpo JSON y la firma que espera esta implementación. Los ensayos locales no miden la contención de DynamoDB ni la latencia de las invocaciones remotas.

## Referencias

Amazon Web Services. (s. f.-a). *Best practices for handling concurrent updates in DynamoDB*. https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/BestPractices_ImplementingVersionControl.html

Amazon Web Services. (s. f.-b). *HttpApiAuth*. https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-property-httpapi-httpapiauth.html

Amazon Web Services. (s. f.-c). *Invoke a Lambda Event Function synchronously*. https://docs.aws.amazon.com/lambda/latest/dg/invocation-sync.html
