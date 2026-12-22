# Protocolo Abierto de Sincronización Local por Wi-Fi (`lan-sync` v1)

> **Estado:** Borrador estable `v1`  
> **Naturaleza:** Especificación abierta y neutral de transferencia local de archivos de audio y listas de reproducción por LAN/Wi-Fi bajo demanda. Cualquier emisor o receptor independiente puede implementarla sin compartir código fuente ni marcas.

---

## 1. Principios de diseño

1. **Bajo demanda (sin daemons 24/7):** El emisor únicamente abre un micro-servidor temporal mientras el usuario muestra el código QR, y cierra el socket automáticamente al finalizar, cerrar la ventana o alcanzar el tiempo límite de inactividad (`600 s`).
2. **Solo lectura estricta:** El receptor únicamente puede leer el manifiesto (`GET /sync/manifest`) y descargar archivos (`GET /sync/file/{id}`). No existen rutas de escritura, borrado ni ejecución.
3. **Zero-Trust en LAN:**
   - **HTTPS obligatorio (`TLS 1.2+`)** con certificado autofirmado efímero (ECDSA P-256) generado por sesión.
   - **TLS Certificate Pinning:** el código QR entrega la huella `SHA-256` del certificado DER (`cert_sha256`). El receptor **debe** rechazar cualquier conexión cuyo certificado no coincida exactamente con esa huella.
   - **Extensión SAN obligatoria:** el certificado incluye todas las direcciones IPv4 LAN del emisor en `SubjectAlternativeName` (`IPAddress`).
   - **Token efímero por sesión:** cabecera `Authorization: Bearer <token>` (32 bytes aleatorios, comparación en tiempo constante). Tras 10 intentos fallidos, el emisor revoca y cierra la sesión.
4. **Cero Path Traversal:** Los archivos se identifican únicamente por **IDs opacos** generados al iniciar la sesión.
5. **Sincronización incremental:** Cada entrada del manifiesto incluye su hash `sha256` para omitir archivos idénticos ya existentes en destino.

---

## 2. Descubrimiento mediante Código QR

```json
{
  "proto": "lan-sync",
  "v": 1,
  "session_id": "ls_8f3a9c12b4e7",
  "ip": "192.168.1.23",
  "port": 8790,
  "token": "urlsafe-random-token-32-bytes",
  "cert_sha256": "64-hex-lowercase-sha256-of-peer-cert-der",
  "name": "Nombre de la carpeta",
  "files": 19,
  "bytes": 142892140
}
```

---

## 3. Endpoints HTTPS (solo lectura)

Base URL: `https://<ip>:<port>` con cabecera obligatoria `Authorization: Bearer <token>`.

- **`GET /sync/manifest`**: devuelve `{proto: "lan-sync", v: 1, session_id, folder_name, total_files, total_bytes, expires_at, files: [{id, name, kind, mime, size, sha256, mtime}]}`.
- **`GET /sync/file/{id}`**: streaming de solo lectura (`200 OK` / `206 Partial Content`) con cabecera `X-Content-SHA256`.
