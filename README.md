# AudREd · Network Pulse Desk

**Un monitor ligero de red local para Windows, desarrollado por Nah086.**

AudREd ayuda a distinguir entre problemas de conexión local, falta de respuesta de destinos externos, problemas de DNS y equipos críticos que dejaron de responder. No necesita instalar Python cuando se utiliza la edición portátil.

## Descargar y abrir

La versión para Windows x64 se publica en **Releases** tras superar sus pruebas.

1. Descarga `AudREd.exe` o el ZIP portátil.
2. Si eliges el ZIP, descomprímelo y abre `AudREd.exe`.
3. La aplicación detecta la configuración IPv4 y comienza la monitorización.

El ejecutable no tiene todavía firma digital de editor. La identidad Nah086 sí figura en la interfaz y los metadatos de Windows; puedes verificar el archivo mediante el SHA-256 de la publicación.

## Novedades 1.0.1

Interfaz renovada: espacio de trabajo claro, barra lateral grafito, acentos índigo, tarjetas de métricas y nuevo icono. Se conserva el motor de diagnóstico y todas las funciones de la versión anterior.

## Funciones

### Monitor en vivo

- Detección de interfaz activa, IPv4, máscara, puerta de enlace y DNS configurados.
- Ping periódico al router, al primer DNS configurado, a 1.1.1.1 y a 8.8.8.8.
- Consulta DNS real por UDP del dominio example.com al servidor configurado; usa 1.1.1.1 como alternativa si no hay un DNS IPv4 detectable.
- Gráfico de latencia, promedio y proporción de muestras sin respuesta; hasta 90 muestras por equipo.
- Intervalo configurable de 2 a 60 segundos entre rondas.
- Objetivos personalizados (hasta 24), marcados opcionalmente como críticos.

### Dispositivos LAN

- Exploración **manual** de la subred IPv4 privada de la interfaz detectada mediante ping y tabla de vecinos ARP.
- Muestra IPv4, MAC si está disponible, estado, latencia y nota.
- En redes mayores que /24, limita la exploración activa a la /24 del propio equipo (hasta 254 direcciones utilizables). No intenta escanear redes públicas ni puertos.
- Selecciona un dispositivo descubierto y añádelo al monitor como servidor, impresora, cámara u otro equipo.

### Alertas y diagnóstico

- Registra el primer fallo ICMP de un equipo que venía respondiendo.
- Marca sin respuesta después de dos muestras consecutivas fallidas y emite aviso sonoro para equipos críticos.
- Registra recuperación y duración aproximada de la interrupción.
- Guarda hasta 500 eventos en memoria y permite exportarlos a CSV UTF-8.
- Distingue indicios de problemas locales, ausencia de respuesta de IP externas o fallo de resolución DNS.

## Aclaraciones

- La falta de respuesta a ping **no demuestra** que un equipo esté apagado o que un servicio esté caído; algunos firewalls o dispositivos bloquean ICMP.
- Una entrada de caché ARP no garantiza que un dispositivo siga conectado; la búsqueda LAN no garantiza encontrar todos los equipos.
- Una muestra se toma en cada ronda; una caída más corta que el intervalo puede no detectarse.
- La conexión a una IP pública no prueba que todos los servicios de Internet funcionen. La consulta DNS prueba una resolución concreta.
- La exploración debe usarse únicamente sobre una red local propia o administrada con autorización.
- No hay cuentas ni telemetría. La configuración de destinos personalizados se guarda localmente en `%LOCALAPPDATA%\Nah086\AudREd\settings.json`. No se envían registros a servidores. Los pings y consultas DNS son tráfico de diagnóstico normal hacia los destinos especificados.
- No se requiere privilegio de administrador para el funcionamiento habitual; en redes administradas puede haber políticas que bloqueen herramientas de diagnóstico.

## Desarrollo desde código fuente

Python 3.11+ con Tkinter. No se requieren paquetes externos para el motor.

```powershell
git clone https://github.com/Edwar-Nah086/AudRed.git
cd AudRed
python run.py
python -m unittest discover -s tests -v
```

La compilación de Windows se realiza con PyInstaller usando `packaging/build-windows.ps1`. El workflow de GitHub Actions prueba el código y realiza un ping de loopback y una prueba de interfaz en el ejecutable empaquetado antes de publicarlo. Las pruebas de escaneo y DNS utilizan datos simulados y no recorren ninguna red real.

## Autor

**Nah086** — AudREd 1.0.1.
