# KiwiSync v1 — Especificación Abierta de Sincronización Local por Wi-Fi

> **Estado:** Borrador estable `v1`  
> **Naturaleza:** Especificación abierta y neutral de protocolo de transferencia local de archivos de audio y listas de reproducción por LAN/Wi-Fi bajo demanda. Cualquier emisor o receptor independiente puede implementarla sin compartir código fuente.

---

## 1. Principios de diseño

1. **Bajo demanda (sin daemons 24/7):** El emisor únicamente abre un micro-servidor temporal mientras el usuario muestra el código QR, y cierra el socket automáticamente al finalizar, cerrar la ventana o alcanzar el tiempo límite de inactividad (`600 s`).
2. **Solo lectura estricta:** El receptor únicamente puede leer el manifiesto (`GET /sync/manifest`) y descargar archivos (`GET /sync/file/{id}`). No existen rutas de escritura, borrado ni ejecución.
3. **Zero-Trust en LAN:**
   - **HTTPS obligatorio (`TLS 1.2+`)** con certificado autofirmado efímero (ECDSA P-256) generado por sesión.
   - **TLS Certificate Pinning:** el código QR entrega la huella `SHA-256` del certificado DER (`cert_sha256`). El receptor **debe** rechazar cualquier conexión cuyo certificado no coincida exactamente con esa huella.
   - **Extensión SAN obligatoria:** el certificado incluye todas las direcciones IPv4 LAN del emisor en `SubjectAlternativeName` (`IPAddress`), garantizando compatibilidad con clientes estrictos (OkHttp / Android `HttpsURLConnection`).
   - **Token efímero por sesión:** cabecera `Authorization: Bearer <token>` (32 bytes aleatorios, comparación en tiempo constante). Tras 10 intentos fallidos, el emisor revoca y cierra la sesión.
4. **Cero Path Traversal:** Los archivos se identifican únicamente por **IDs opacos** generados al iniciar la sesión. El emisor jamás interpreta rutas enviadas por el cliente.
5. **Sincronización incremental:** Cada entrada del manifiesto incluye su hash `sha256` para que el receptor omita archivos que ya posee localmente.

---

## 2. Descubrimiento mediante Código QR

El código QR codifica un objeto JSON compacto en UTF-8 (corrección de error `M`, módulos oscuros sobre fondo blanco con *quiet zone* de al menos 4 módulos):

```json
{
  "proto": "kiwisync",
  "v": 1,
  "session_id": "ks_8f3a9c12b4e7",
  "ip": "192.168.1.23",
  "port": 8790,
  "token": "urlsafe-random-token-32-bytes",
  "cert_sha256": "64-hex-lowercase-sha256-of-peer-cert-der",
  "name": "Nombre de la carpeta",
  "files": 19,
  "bytes": 142892140
}
```

| Campo | Tipo | Descripción |
| :--- | :--- | :--- |
| `proto` | `string` | Siempre `"kiwisync"`. |
| `v` | `int` | Versión del protocolo (`1`). |
| `session_id` | `string` | Identificador opaco único de la sesión actual. |
| `ip` | `string` | Dirección IPv4 LAN del emisor (incluida en SAN del certificado TLS). |
| `port` | `int` | Puerto TCP HTTPS efímero (por defecto `8790`, rango dinámico `8790..8809`). |
| `token` | `string` | Secreto aleatorio de sesión requerido en `Authorization: Bearer <token>`. |
| `cert_sha256` | `string` | Huella SHA-256 en hexadecimal minúscula (64 caracteres) del certificado X.509 en formato DER. |
| `name` | `string` | Nombre sugerido de la carpeta o colección local. |
| `files` | `int` | Cantidad total de archivos disponibles en el manifiesto. |
| `bytes` | `int` | Tamaño total acumulado en bytes. |

---

## 3. Endpoints HTTPS (solo lectura)

Base URL: `https://<ip>:<port>`

Toda petición debe incluir:
```http
Authorization: Bearer <token>
```

Cualquier método distinto de `GET` (o `HEAD`) debe responder `405 Method Not Allowed`.  
Cualquier petición sin token o con token inválido debe responder `401 Unauthorized`.

### 3.1. `GET /sync/manifest`

Devuelve la lista inmutable de archivos disponibles en la sesión (`.mp3` y `.m3u8` regulares en el directorio compartido).

**Respuesta `200 OK` (`application/json; charset=utf-8`):**
```json
{
  "proto": "kiwisync",
  "v": 1,
  "session_id": "ks_8f3a9c12b4e7",
  "folder_name": "Rock 2000s",
  "total_files": 2,
  "total_bytes": 8413526,
  "expires_at": 1797912000,
  "files": [
    {
      "id": "f_0001_a1b2c3d4",
      "name": "Toxicity.mp3",
      "kind": "audio",
      "mime": "audio/mpeg",
      "size": 8412390,
      "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "mtime": 1797901234
    },
    {
      "id": "f_0002_9f8e7d6c",
      "name": "Rock 2000s.m3u8",
      "kind": "playlist",
      "mime": "audio/x-mpegurl",
      "size": 1136,
      "sha256": "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8b",
      "mtime": 1797901235
    }
  ]
}
```

| Campo en `files[]` | Tipo | Descripción |
| :--- | :--- | :--- |
| `id` | `string` | ID opaco único dentro de la sesión (`^[A-Za-z0-9_-]+$`). |
| `name` | `string` | Nombre base sanitizado del archivo (sin barras ni rutas padre). |
| `kind` | `string` | `"audio"` (`.mp3`) o `"playlist"` (`.m3u8`). |
| `mime` | `string` | Tipo MIME (`audio/mpeg` o `audio/x-mpegurl`). |
| `size` | `int` | Tamaño exacto en bytes. |
| `sha256` | `string` | Hash SHA-256 hex minúsculas del contenido del archivo. |
| `mtime` | `int` | Timestamp UNIX (segundos) de última modificación. |

### 3.2. `GET /sync/file/{id}`

Entrega el contenido binario del archivo identificado por `{id}` en streaming por bloques.

**Cabeceras de respuesta (`200 OK` o `206 Partial Content` si el cliente envía `Range`):**
- `Content-Type`: `audio/mpeg` o `audio/x-mpegurl; charset=utf-8`
- `Content-Length`: longitud exacta del cuerpo enviado
- `X-Content-SHA256`: hash SHA-256 del archivo completo
- `Accept-Ranges`: `bytes`
- `Cache-Control`: `no-store`

**Códigos de error esperados:**
- `401 Unauthorized`: token ausente o inválido.
- `404 Not Found`: `{id}` inexistente o ruta desconocida.
- `405 Method Not Allowed`: método HTTP distinto de `GET`.
- `416 Range Not Satisfiable`: cabecera `Range` inválida o fuera de límites.

---

## 4. Recomendaciones para clientes receptores (ej. Android / KiwiDeck)

1. **Verificación TLS:** Validar que `SHA-256(peerCertificate.encoded)` coincida con `cert_sha256` del QR (ignorando la cadena de CAs del sistema únicamente cuando el pin coincide exactamente).
2. **Validación de `name`:** Aunque el emisor sanitiza `name`, el receptor debe tomar solo el nombre base y rechazar nombres con `/`, `\`, `..` o caracteres de control antes de escribir vía SAF (`ACTION_OPEN_DOCUMENT_TREE`).
3. **Sincronización incremental:** Si ya existe un archivo con el mismo `sha256` (o mismo nombre + tamaño + `sha256`), omitir su descarga.
4. **Integridad:** Calcular el `SHA-256` durante el streaming y descartar el archivo temporal si no coincide con `sha256` del manifiesto / `X-Content-SHA256`.
5. **Orden de importación:** Descargar primero los archivos `kind == "audio"` y al final los `kind == "playlist"` (`.m3u8`) para que el reindexador local resuelva todas las pistas de inmediato.
