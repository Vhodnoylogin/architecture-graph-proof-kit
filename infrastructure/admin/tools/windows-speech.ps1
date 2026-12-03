# Windows-only adapter. JSON request avoids shell interpolation and command-line text limits.
param([Parameter(Mandatory=$true)][string]$Request,
      [Parameter(Mandatory=$true)][string]$Output)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$task = Get-Content -LiteralPath $Request -Raw -Encoding UTF8 | ConvertFrom-Json
$utf8 = New-Object System.Text.UTF8Encoding($false)
if (Test-Path -LiteralPath $Output) { throw 'Output already exists' }
if ($task.action -eq 'info') {
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $voices = @($synth.GetInstalledVoices() | Where-Object Enabled | ForEach-Object {
            @{ name=$_.VoiceInfo.Name; language=$_.VoiceInfo.Culture.Name }
        })
        $recognizers = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | ForEach-Object {
            @{ name=$_.Name; language=$_.Culture.Name }
        })
        [IO.File]::WriteAllText($Output, (@{ voices=$voices; recognizers=$recognizers } | ConvertTo-Json -Depth 8), $utf8)
    } finally { $synth.Dispose() }
} elseif ($task.action -eq 'speak') {
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        if ($task.voice) { $synth.SelectVoice([string]$task.voice) }
        elseif ($task.language) {
            $voice = $synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq $task.language } | Select-Object -First 1
            if (-not $voice) { throw ('No voice for language: ' + $task.language) }
            $synth.SelectVoice($voice.VoiceInfo.Name)
        }
        $text = [IO.File]::ReadAllText([string]$task.textFile, [Text.Encoding]::UTF8)
        $synth.SetOutputToWaveFile($Output)
        $synth.Speak($text)
    } finally { $synth.Dispose() }
} elseif ($task.action -eq 'transcribe') {
    # Managed event handlers avoid invoking PowerShell on a recognition worker without a runspace.
    # Multiple mode consumes the whole finite WAV, including pauses/rejected phrases.
    Add-Type -ReferencedAssemblies System.Speech -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Speech.Recognition;
using System.Threading;
public static class ProjectSpeech {
    public static List<Dictionary<string, object>> Read(string input, string language) {
        var segments = new List<Dictionary<string, object>>();
        using (var done = new ManualResetEvent(false))
        using (var engine = new SpeechRecognitionEngine(new CultureInfo(language))) {
            Exception failure = null;
            engine.LoadGrammar(new DictationGrammar());
            engine.InitialSilenceTimeout = TimeSpan.FromSeconds(300);
            engine.SetInputToWaveFile(input);
            EventHandler<SpeechRecognizedEventArgs> recognized = (s, e) => {
                lock (segments) {
                    segments.Add(new Dictionary<string, object> {
                        {"text", e.Result.Text}, {"confidence", e.Result.Confidence},
                        {"startSeconds", e.Result.Audio.AudioPosition.TotalSeconds},
                        {"durationSeconds", e.Result.Audio.Duration.TotalSeconds}
                    });
                }
            };
            EventHandler<RecognizeCompletedEventArgs> completed = (s, e) => { failure = e.Error; done.Set(); };
            engine.SpeechRecognized += recognized;
            engine.RecognizeCompleted += completed;
            try {
                engine.RecognizeAsync(RecognizeMode.Multiple);
                if (!done.WaitOne(TimeSpan.FromSeconds(330))) {
                    engine.RecognizeAsyncCancel();
                    throw new TimeoutException("Recognition exceeded 330 seconds");
                }
                if (failure != null) throw failure;
                return segments;
            } finally {
                engine.SpeechRecognized -= recognized;
                engine.RecognizeCompleted -= completed;
            }
        }
    }
}
'@
    $segments = @([ProjectSpeech]::Read([string]$task.input, [string]$task.language))
    [IO.File]::WriteAllText($Output, (@{ engine='windows-speech'; language=$task.language; segments=$segments } | ConvertTo-Json -Depth 8), $utf8)
} else { throw 'Unknown speech action' }
