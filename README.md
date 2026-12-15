# Módulo 3. Diseñando arquitecturas resilientes


Diplomado en Arquitectura de Software y Cloud Computing, Pontificia Universidad Javeriana Cali.

La API conserva una respuesta mínima mientras acumula fallos y recupera funciones por etapas. El equipo puede reproducir el caso en Python sin una cuenta de AWS. La [arquitectura](docs/arquitectura.md) explica las decisiones, los límites y la lectura de las métricas.

## Ejecutar en local

Usa Git y Python 3.13 en macOS o Linux. Desde una terminal, instala el SDK de AWS y ejecuta las pruebas.

```sh
git clone https://github.com/victorjimenezdev/m3-arquitecturas-resilientes.git
cd m3-arquitecturas-resilientes
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s test -v
python lab.py --output build/simulacion.ndjson
```

El simulador adelanta el reloj tres segundos por solicitud. Debes obtener 140 respuestas, 35 fallos intencionales, diez cambios de nivel y nivel final 1. Cada archivo de salida es nuevo. Cambia el nombre si repites la prueba.

Para probar una petición manual, ejecuta `python local.py`. En otra terminal envía lo siguiente.

```sh
curl -i -H 'Content-Type: application/json' \
  --data '{"message":"prueba","error":false}' \
  http://127.0.0.1:8787/prod/service-api
```

El primer éxito devuelve HTTP 200, un comprobante y dos resúmenes del mensaje. Cambia `error` a `true` para inyectar un fallo HTTP 500. Observa el quinto y el décimo fallo dentro de un minuto. `x-served-level` identifica el nivel que atendió la petición. `x-next-level` indica el nivel que queda activo. Detén el servidor con Ctrl+C. Su estado se conserva en memoria hasta que termine el proceso.

## Probar con el archivo original

Instala k6 y OpenSSL. Descarga `reto3.js` del canal del curso. Ajusta la ruta del archivo en el comando. `lab.py` inicia su propio servidor.

```sh
mkdir -p build
python lab.py --script /ruta/reto3.js --output build/local.ndjson 2>build/k6-local.log
python lab.py --verify build/local.ndjson
```

El script tiene un destino fijo. Usa `lab.py` para evitar enviar datos a ese destino. `lab.py` comprueba la huella SHA-256 del archivo y conserva sus bytes. Dirige k6 a un servidor TLS temporal en la interfaz local. Bloquea las IP externas de k6. Solo ese tramo usa un certificado local sin verificar.

El enunciado menciona seis minutos. El archivo ejecuta siete bloques de 20 peticiones con pausas de tres segundos y una espera de sincronización. Los bloques inyectan 5, 0, 15, 0, 15, 0 y 0 fallos. k6 cuenta los 35 códigos 500 como errores HTTP. El verificador exige ese patrón y rechaza ejecuciones incompletas. El tiempo de respuesta puede agotar el límite de ocho minutos del escenario.

## Usar el despliegue de AWS

El stack del laboratorio se llama `javeriana-m3` y está en Ohio, `us-east-2`. Coordina la prueba con el equipo para que nadie más invoque la API durante la medición. El repositorio es público. La API requiere [autorización IAM](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-access-control-iam.html).

Usa AWS CLI v2 con una sesión propia. Necesitas `cloudformation:DescribeStacks` sobre el stack y `execute-api:Invoke` sobre la ruta que indica la salida `InvokeResource`. El SDK toma las credenciales del perfil. El proyecto funciona sin archivo `.env`.

```sh
aws sts get-caller-identity --profile javeriana-m3 --region us-east-2
aws cloudformation describe-stacks --profile javeriana-m3 --region us-east-2 \
  --stack-name javeriana-m3 --query 'Stacks[0].StackStatus'
python lab.py --profile javeriana-m3 --smoke --output build/smoke.ndjson
```

La prueba corta comprueba HTTP 403 sin firma, 400 con un cuerpo inválido y 200 en nivel completo. La última petición incrementa la versión. Comprueba que el servicio esté en nivel 1. Deja pasar 60 segundos desde el último fallo. Si el servicio sigue degradado, envía peticiones sanas antes de medir.

```sh
python lab.py --profile javeriana-m3 --script /ruta/reto3.js \
  --output build/aws.ndjson 2>build/k6-aws.log
python lab.py --verify build/aws.ndjson
```

`lab.py` firma cada petición con la firma de AWS SigV4 y verifica el certificado de AWS. Cada línea de la traza incluye la iteración, el identificador de solicitud, la versión y ambos niveles. Usa el identificador para buscar el evento en CloudWatch. Conserva las trazas fuera de Git.

## Crear una copia en otra cuenta

Este paso crea recursos facturables y roles de IAM. Úsalo solo en una cuenta de laboratorio autorizada, con permisos para desplegar. Sustituye `PERFIL-DE-LA-COPIA` por un perfil distinto al del stack compartido. Verifica el número de cuenta antes del despliegue. El nombre del stack debe estar libre en esa cuenta. Usa ese perfil también al probar tu copia.

```sh
mkdir -p build
python infra.py > build/m3.json
aws sts get-caller-identity --profile PERFIL-DE-LA-COPIA --region us-east-2
aws cloudformation deploy --profile PERFIL-DE-LA-COPIA --region us-east-2 \
  --stack-name javeriana-m3 --template-file build/m3.json \
  --capabilities CAPABILITY_IAM
```

Al terminar, conserva las evidencias y elimina en CloudFormation solo la copia de laboratorio que hayas creado. Eliminar el stack borra también su tabla y los grupos de registros.

## Código y entrega

| Archivo | Función |
| --- | --- |
| `src/router.py` | Decide el nivel, guarda la salud y emite métricas. |
| `src/services.py` | Implementa los tres servicios. |
| `infra.py` | Genera la plantilla de CloudFormation con el código Python. |
| `local.py` y `lab.py` | Ejecutan el servidor de desarrollo y los ensayos. |
| `test/test_m3.py` | Comprueba transiciones, errores, concurrencia y plantilla. |

Para generar el ZIP del código confirmado en Git, ejecuta `git archive --format=zip -o M3-python.zip HEAD`. El equipo debe adjuntar el informe en PDF y presentar la demostración en vivo o en video. El script del curso y los datos de acceso quedan fuera del paquete.
