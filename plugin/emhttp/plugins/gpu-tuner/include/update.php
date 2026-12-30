<?php
/*
 * Validate GPU Tuner settings before Unraid's update.php writes gpu-tuner.cfg.
 *
 * update.php includes this file with $keys (the current configuration) and $_POST in scope,
 * then writes every non-# POST field using KEY="value" without escaping.  Keep this validation
 * strict and never trust the raw POST text.
 */

$gpuTunerDefaults = [
    'PORT' => '8765',
    'PUBLIC_URL' => '',
    'LAN_IP' => '',
    'BIND_IP' => '',
];

$gpuTunerHelper = defined('GPU_TUNER_UNRAID_HELPER')
    ? GPU_TUNER_UNRAID_HELPER
    : '/usr/local/lib/gpu-tuner/gpu-tuner-unraid';
$gpuTunerDataDir = defined('GPU_TUNER_DATA_DIR')
    ? GPU_TUNER_DATA_DIR
    : '/boot/config/plugins/gpu-tuner';
$gpuTunerCfgPath = rtrim($gpuTunerDataDir, '/') . '/gpu-tuner.cfg';

$gpuTunerLog = static function ($message) {
    if (function_exists('write_log')) {
        write_log('gpu-tuner: ' . $message);
    }
};

if (!function_exists('gpu_tuner_validate_url_with_helper')) {
    function gpu_tuner_validate_url_with_helper($helper, $value)
    {
        $descriptors = [
            0 => ['pipe', 'r'],
            1 => ['pipe', 'w'],
            2 => ['pipe', 'w'],
        ];
        $pipes = [];
        $process = @proc_open([$helper, 'validate-url'], $descriptors, $pipes);
        if (!is_resource($process)) {
            return false;
        }
        fwrite($pipes[0], $value);
        fclose($pipes[0]);
        stream_get_contents($pipes[1]);
        stream_get_contents($pipes[2]);
        fclose($pipes[1]);
        fclose($pipes[2]);
        return proc_close($process) === 0;
    }
}

$gpuTunerCanonicalPort = static function ($value) {
    if (!is_string($value)) {
        return null;
    }
    $value = trim($value);
    if (!preg_match('/^[0-9]+$/', $value)) {
        return null;
    }
    $digits = ltrim($value, '0');
    if ($digits === '' || strlen($digits) > 5) {
        return null;
    }
    $port = (int) $digits;
    if ($port < 1024 || $port > 65535) {
        return null;
    }
    return (string) $port;
};

$gpuTunerCanonicalLanIp = static function ($value) {
    if (!is_string($value)) {
        return null;
    }
    $value = trim($value);
    if ($value === '') {
        return '';
    }
    if (filter_var($value, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) === false) {
        return null;
    }
    $packed = @inet_pton($value);
    if ($packed === false || strlen($packed) !== 4) {
        return null;
    }
    $canonical = inet_ntop($packed);
    if (!is_string($canonical)) {
        return null;
    }
    $octets = array_map('intval', explode('.', $canonical));
    if (count($octets) !== 4) {
        return null;
    }
    // Reject addresses that can never be a browser-facing LAN address:
    // 0.0.0.0/8, loopback, link-local, multicast and reserved/broadcast.
    if (
        $octets[0] === 0
        || $octets[0] === 127
        || ($octets[0] === 169 && $octets[1] === 254)
        || $octets[0] >= 224
    ) {
        return null;
    }
    return $canonical;
};

$gpuTunerCanonicalBindIp = static function ($value) {
    if (!is_string($value)) {
        return null;
    }
    $value = trim($value);
    if ($value === '') {
        return '';
    }
    if (filter_var($value, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) === false) {
        return null;
    }
    $packed = @inet_pton($value);
    if ($packed === false || strlen($packed) !== 4) {
        return null;
    }
    $canonical = inet_ntop($packed);
    if (!is_string($canonical)) {
        return null;
    }
    $octets = array_map('intval', explode('.', $canonical));
    if (count($octets) !== 4) {
        return null;
    }
    // Allow 0.0.0.0 (all interfaces) and 127.0.0.1 (local only), but reject
    // multicast/reserved/link-local addresses and the rest of 0.0.0.0/8.
    if ($octets[0] === 0) {
        return $canonical === '0.0.0.0' ? $canonical : null;
    }
    if ($octets[0] === 127) {
        return $canonical === '127.0.0.1' ? $canonical : null;
    }
    if (($octets[0] === 169 && $octets[1] === 254) || $octets[0] >= 224) {
        return null;
    }
    return $canonical;
};

$gpuTunerCanonicalPublicUrl = static function ($value) use ($gpuTunerHelper) {
    if (!is_string($value)) {
        return null;
    }
    if ($value === '') {
        return '';
    }
    if (strlen($value) > 2048) {
        return null;
    }
    // Whitespace, control characters, quotes and backslashes could corrupt the quoted INI value.
    if (preg_match('/[\x00-\x20\x7f"\\\\]/', $value)) {
        return null;
    }
    return gpu_tuner_validate_url_with_helper($gpuTunerHelper, $value) ? $value : null;
};

$gpuTunerValidators = [
    'PORT' => $gpuTunerCanonicalPort,
    'PUBLIC_URL' => $gpuTunerCanonicalPublicUrl,
    'LAN_IP' => $gpuTunerCanonicalLanIp,
    'BIND_IP' => $gpuTunerCanonicalBindIp,
];

$gpuTunerPrevious = [];
if (isset($keys) && is_array($keys)) {
    $gpuTunerPrevious = $keys;
} else {
    $loaded = @parse_ini_file($gpuTunerCfgPath, false, INI_SCANNER_RAW);
    if (is_array($loaded)) {
        foreach ($loaded as $key => $value) {
            if (is_string($value) && strlen($value) >= 2 && $value[0] === '"' && substr($value, -1) === '"') {
                $value = substr($value, 1, -1);
            }
            $gpuTunerPrevious[$key] = $value;
        }
    }
}

$gpuTunerFallback = static function ($key) use ($gpuTunerPrevious, $gpuTunerDefaults, $gpuTunerValidators) {
    $candidate = $gpuTunerPrevious[$key] ?? $gpuTunerDefaults[$key];
    if (!is_string($candidate)) {
        return $gpuTunerDefaults[$key];
    }
    $canonical = $gpuTunerValidators[$key]($candidate);
    return $canonical !== null ? $canonical : $gpuTunerDefaults[$key];
};

if (!isset($_POST) || !is_array($_POST)) {
    $_POST = [];
}

// Only the plugin settings fields may be written to gpu-tuner.cfg, and Unraid's
// update.php must be writing our own config file with our own apply command.
$gpuTunerAllowed = array_keys($gpuTunerDefaults);
$gpuTunerTargetFile = $_POST['#file'] ?? null;
$gpuTunerValidFiles = [
    'gpu-tuner/gpu-tuner.cfg',
    '/boot/config/plugins/gpu-tuner/gpu-tuner.cfg',
];
if (!is_string($gpuTunerTargetFile) || !in_array($gpuTunerTargetFile, $gpuTunerValidFiles, true)) {
    $save = false;
    unset($_POST['#command'], $_POST['#arg'], $_POST['#env']);
    $gpuTunerLog('unexpected settings file target ignored');
} else {
    $gpuTunerCommand = $_POST['#command'] ?? null;
    if ($gpuTunerCommand !== null && $gpuTunerCommand !== '/plugins/gpu-tuner/scripts/apply') {
        unset($_POST['#command'], $_POST['#arg'], $_POST['#env']);
        $gpuTunerLog('unexpected settings command ignored');
    }
}

// Ignore Unraid update.php directives that could alter the write format or supply
// attacker-controlled default values. Keep only the directives this form emits.
foreach (array_keys($_POST) as $key) {
    if (!is_string($key)) {
        unset($_POST[$key]);
        continue;
    }
    if ($key === '') {
        unset($_POST[$key]);
        continue;
    }
    if ($key[0] === '#') {
        if (!in_array($key, ['#file', '#include', '#command', '#default'], true)) {
            unset($_POST[$key]);
        }
        continue;
    }
    if (!in_array($key, $gpuTunerAllowed, true)) {
        unset($_POST[$key]);
    }
}
if (isset($keys) && is_array($keys)) {
    foreach (array_keys($keys) as $key) {
        if (!is_string($key) || !in_array($key, $gpuTunerAllowed, true)) {
            unset($keys[$key]);
        }
    }
}

// The Default button makes Unraid's update.php substitute default values after this
// include. Supply our own safe defaults and never trust POST #defaults/#defaultfile.
if (isset($_POST['#default'])) {
    $default = $gpuTunerDefaults;
    unset($_POST['#defaultfile'], $_POST['#defaults']);
}

foreach ($gpuTunerAllowed as $key) {
    if (!array_key_exists($key, $_POST)) {
        $_POST[$key] = $gpuTunerFallback($key);
        continue;
    }
    $raw = $_POST[$key];
    if (!is_string($raw)) {
        $gpuTunerLog("invalid $key ignored; keeping previous value");
        $_POST[$key] = $gpuTunerFallback($key);
        continue;
    }
    $canonical = $gpuTunerValidators[$key]($raw);
    if ($canonical === null) {
        $gpuTunerLog("invalid $key ignored; keeping previous value");
        $_POST[$key] = $gpuTunerFallback($key);
    } else {
        $_POST[$key] = $canonical;
    }
}
