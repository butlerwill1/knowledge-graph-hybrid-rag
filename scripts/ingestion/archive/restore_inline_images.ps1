param(
    [string]$SourceRoot = "knowledge\Personal (Web)",
    [string]$CleanedRoot = "cleaned-samples\Personal (Web)",
    [string]$OutputRoot = "cleaned-with-images\Personal (Web)",
    [string[]]$Sections = @("Culture", "Philosophy", "Psychology", "Career")
)

$ErrorActionPreference = "Stop"

function Get-FileHashValue {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Get-CleanCaption {
    param(
        [string]$AltText,
        [string]$NearbyText,
        [int]$Number
    )

    $caption = [System.Net.WebUtility]::HtmlDecode($AltText)
    $hasMojibakeMarker = $caption.IndexOf([char]0x00C3) -ge 0 -or
        $caption.IndexOf([char]0x00C2) -ge 0 -or
        $caption.IndexOf([char]0x00E2) -ge 0
    if ($hasMojibakeMarker) {
        $repaired = [Text.Encoding]::UTF8.GetString(
            [Text.Encoding]::GetEncoding(1252).GetBytes($caption)
        )
        if ($repaired.IndexOf([char]0xFFFD) -lt 0) {
            $caption = $repaired
        }
    }
    $caption = $caption -replace '(?i)^\s*Machine generated alternative text:\s*', ''
    $caption = $caption -replace '(?i)^\s*Image result for\s*', ''
    $caption = $caption -replace '\S+\.assets/\S+', ''
    $caption = $caption -replace '\$value(?:-\d+)?\.bin', ''
    $caption = $caption -replace '[\r\n\t]+', ' '
    $caption = $caption -replace '[\[\]()]', ' '
    $caption = $caption -replace '\s{2,}', ' '
    $caption = $caption.Trim(' ', '-', ':')

    if ([string]::IsNullOrWhiteSpace($caption)) {
        $lines = $NearbyText -split "`r?`n" |
            ForEach-Object { ($_ -replace '^\s*[#>*+\-\d.)]+\s*', '').Trim() } |
            Where-Object { $_ -and $_ -notmatch '^!\[' }
        if ($lines.Count -gt 0) {
            $caption = $lines[-1]
        }
    }

    $caption = $caption -replace '\S+\.assets/\S+', ''
    $caption = $caption -replace '\$value(?:-\d+)?\.bin', ''
    $caption = $caption -replace '[\[\]()]', ' '
    $caption = $caption -replace '\s{2,}', ' '
    $caption = $caption.Trim(' ', '-', ':')

    if ([string]::IsNullOrWhiteSpace($caption)) {
        $caption = "Image $Number from the original OneNote page"
    }

    if ($caption.Length -gt 180) {
        $caption = $caption.Substring(0, 177).TrimEnd() + "..."
    }

    return $caption -replace '[<>]', ''
}

foreach ($section in $Sections) {
    $sourceSection = Join-Path $SourceRoot $section
    $cleanedSection = Join-Path $CleanedRoot $section
    $outputSection = Join-Path $OutputRoot $section

    New-Item -ItemType Directory -Path $outputSection -Force | Out-Null
    Copy-Item -Path (Join-Path $cleanedSection '*') -Destination $outputSection -Recurse -Force

    Get-ChildItem -LiteralPath $sourceSection -File -Filter '*.md' | ForEach-Object {
        $sourceNote = $_
        $outputNote = Join-Path $outputSection $sourceNote.Name
        if (-not (Test-Path -LiteralPath $outputNote)) {
            return
        }

        $sourceText = [IO.File]::ReadAllText($sourceNote.FullName, [Text.Encoding]::UTF8)
        $outputText = [IO.File]::ReadAllText($outputNote, [Text.Encoding]::UTF8)
        $sourceImages = [regex]::Matches(
            $sourceText,
            '!\[(?<alt>[\s\S]*?)\]\((?<path>[^)]+)\)'
        )
        if ($sourceImages.Count -eq 0) {
            return
        }

        $alreadyLinkedHashes = [System.Collections.Generic.HashSet[string]]::new()
        $outputLinks = [regex]::Matches(
            $outputText,
            '!\[[\s\S]*?\]\((?<path>[^)]+)\)'
        )
        foreach ($link in $outputLinks) {
            $relative = [Uri]::UnescapeDataString($link.Groups['path'].Value.Trim('<>')) -replace '/', '\'
            $linkedPath = Join-Path $outputSection $relative
            if (Test-Path -LiteralPath $linkedPath) {
                [void]$alreadyLinkedHashes.Add((Get-FileHashValue -Path $linkedPath))
            }
        }

        $restored = [System.Collections.Generic.List[string]]::new()
        $number = 0
        foreach ($image in $sourceImages) {
            $number++
            $sourceRelative = [Uri]::UnescapeDataString($image.Groups['path'].Value.Trim('<>')) -replace '/', '\'
            $sourceImage = Join-Path $sourceSection $sourceRelative
            if (-not (Test-Path -LiteralPath $sourceImage)) {
                throw "Missing source image: $sourceImage"
            }

            $sourceHash = Get-FileHashValue -Path $sourceImage
            if ($alreadyLinkedHashes.Contains($sourceHash)) {
                continue
            }

            $assetDirectoryName = Split-Path $sourceRelative -Parent
            $outputAssetDirectory = Join-Path $outputSection $assetDirectoryName
            $matchingFile = Get-ChildItem -LiteralPath $outputAssetDirectory -File |
                Where-Object { (Get-FileHashValue -Path $_.FullName) -eq $sourceHash } |
                Select-Object -First 1
            if (-not $matchingFile) {
                throw "No preserved output asset matches: $sourceImage"
            }

            $contextStart = [Math]::Max(0, $image.Index - 500)
            $nearbyText = $sourceText.Substring($contextStart, $image.Index - $contextStart)
            $caption = Get-CleanCaption -AltText $image.Groups['alt'].Value -NearbyText $nearbyText -Number $number
            $markdownPath = "$assetDirectoryName/$($matchingFile.Name)"
            $restored.Add("![$caption](<$markdownPath>)")
            $restored.Add("*$caption*")
            $restored.Add("")
            [void]$alreadyLinkedHashes.Add($sourceHash)
        }

        if ($restored.Count -gt 0) {
            $block = @(
                "",
                "## Images from the original OneNote page",
                "",
                "The images below are retained in their original order. Captions come from OneNote's alternative text or nearby source context.",
                "",
                "<!-- restored-original-images:start -->",
                ""
            ) + $restored + @("<!-- restored-original-images:end -->", "")
            $newText = $outputText.TrimEnd() + ("`n" + ($block -join "`n"))
            $utf8WithoutBom = New-Object Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($outputNote, $newText, $utf8WithoutBom)
        }
    }
}
