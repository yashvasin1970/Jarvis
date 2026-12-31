# Reads the text on the screen with Windows' built-in OCR (Windows.Media.Ocr), offline (2026-12-11, used by
# buddy_helper.py when the online vision model is down). The screenshot stays in memory and is never saved.
# -TestImage <png>: read that picture instead of the screen (testing).
# -Boxes: one line per text line as left<TAB>top<TAB>right<TAB>bottom<TAB>text (screen_reader.py, 2026-12-31).
param([string]$TestImage = "", [switch]$Boxes)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime, System.Drawing, System.Windows.Forms
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) {
    $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
[void][Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType = WindowsRuntime]

if ($TestImage) { $bmp = [System.Drawing.Bitmap]::FromFile($TestImage) }
else {
    $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); $g.Dispose()
}
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
$ras = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$dw = New-Object Windows.Storage.Streams.DataWriter($ras.GetOutputStreamAt(0))
$dw.WriteBytes($ms.ToArray()); $ms.Dispose()
Await ($dw.StoreAsync()) ([UInt32]) | Out-Null
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
$sb = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $eng) { $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language "en-US")) }
$res = Await ($eng.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
if ($Boxes) {
    $res.Lines | ForEach-Object {
        $l = ($_.Words | ForEach-Object { $_.BoundingRect.Left } | Measure-Object -Minimum).Minimum
        $t = ($_.Words | ForEach-Object { $_.BoundingRect.Top } | Measure-Object -Minimum).Minimum
        $r = ($_.Words | ForEach-Object { $_.BoundingRect.Right } | Measure-Object -Maximum).Maximum
        $b = ($_.Words | ForEach-Object { $_.BoundingRect.Bottom } | Measure-Object -Maximum).Maximum
        "{0}`t{1}`t{2}`t{3}`t{4}" -f [int]$l, [int]$t, [int]$r, [int]$b, $_.Text
    }
}
else { $res.Lines | ForEach-Object { $_.Text } }
