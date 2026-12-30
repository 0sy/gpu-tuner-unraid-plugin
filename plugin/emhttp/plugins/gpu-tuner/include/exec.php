<?php
/*
 * JSON endpoint for the GPU Tuner settings page.
 *
 * POST only, protected by Unraid's WebGUI CSRF token.  It never accepts file paths or shell
 * fragments from the request and starts helper processes with argument arrays.
 */

$gpuTunerHelper = defined('GPU_TUNER_UNRAID_HELPER')
    ? GPU_TUNER_UNRAID_HELPER
    : '/usr/local/lib/gpu-tuner/gpu-tuner-unraid';
$gpuTunerDataDir = defined('GPU_TUNER_DATA_DIR')
    ? GPU_TUNER_DATA_DIR
    : '/boot/config/plugins/gpu-tuner';
$gpuTunerRcScript = defined('GPU_TUNER_RC_SCRIPT')
    ? GPU_TUNER_RC_SCRIPT
    : '/etc/rc.d/rc.gpu-tuner';
$gpuTunerLogFile = defined('GPU_TUNER_LOG_FILE')
    ? GPU_TUNER_LOG_FILE
    : '/var/log/gpu-tuner.log';
$gpuTunerVarIni = defined('GPU_TUNER_VAR_INI')
    ? GPU_TUNER_VAR_INI
    : '/var/local/emhttp/var.ini';
$gpuTunerConfigFile = defined('GPU_TUNER_CONFIG_FILE')
    ? GPU_TUNER_CONFIG_FILE
    : rtrim($gpuTunerDataDir, '/') . '/gpu-tuner.cfg';

if (!function_exists('gpu_tuner_exec_json')) {
    function gpu_tuner_exec_json($status, $payload)
    {
        http_response_code($status);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        header('X-Content-Type-Options: nosniff');
        echo json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);
        exit;
    }
}

if (!function_exists('gpu_tuner_exec_csrf_token')) {
    function gpu_tuner_exec_csrf_token($path)
    {
        $raw = @file_get_contents($path);
        if (!is_string($raw)) {
            return null;
        }
        if (preg_match('/^\s*csrf_token\s*=\s*"([^"]*)"\s*$/m', $raw, $match)) {
            return $match[1];
        }
        if (preg_match("/^\s*csrf_token\s*=\s*'([^']*)'\s*$/m", $raw, $match)) {
            return $match[1];
        }
        if (preg_match('/^\s*csrf_token\s*=\s*([^\s#;]+)\s*$/m', $raw, $match)) {
            return trim($match[1]);
        }
        return null;
    }
}

if (!function_exists('gpu_tuner_exec_run')) {
    function gpu_tuner_exec_run(array $command, $stdin = null)
    {
        $descriptors = [
            0 => ['pipe', 'r'],
            1 => ['pipe', 'w'],
            2 => ['pipe', 'w'],
        ];
        $pipes = [];
        $process = @proc_open($command, $descriptors, $pipes);
        if (!is_resource($process)) {
            return [null, '', 'Unable to start helper process'];
        }
        if (is_string($stdin)) {
            fwrite($pipes[0], $stdin);
        }
        fclose($pipes[0]);
        $stdout = stream_get_contents($pipes[1]);
        $stderr = stream_get_contents($pipes[2]);
        fclose($pipes[1]);
        fclose($pipes[2]);
        $status = proc_close($process);
        return [$status, is_string($stdout) ? $stdout : '', is_string($stderr) ? $stderr : ''];
    }
}

if (!function_exists('gpu_tuner_exec_read_config')) {
    function gpu_tuner_exec_read_config($path)
    {
        $settings = ['PORT' => '8765', 'PUBLIC_URL' => '', 'LAN_IP' => ''];
        $raw = @file_get_contents($path);
        if (!is_string($raw)) {
            return $settings;
        }
        foreach (preg_split('/\r?\n/', $raw) as $line) {
            if (preg_match('/^\s*([A-Za-z0-9_]+)\s*=\s*"(.*)"\s*$/', $line, $match)) {
                $settings[$match[1]] = $match[2];
            } elseif (preg_match('/^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$/', $line, $match)) {
                $settings[$match[1]] = $match[2];
            }
        }
        return $settings;
    }
}

if (!function_exists('gpu_tuner_exec_valid_public_url')) {
    function gpu_tuner_exec_valid_public_url($value)
    {
        if (!is_string($value) || $value === '' || strlen($value) > 2048) {
            return false;
        }
        if (preg_match('/[\x00-\x20\x7f"\\\\]/', $value)) {
            return false;
        }
        if (strpos($value, '?') !== false || strpos($value, '#') !== false) {
            return false;
        }
        $parts = @parse_url($value);
        if (!is_array($parts)) {
            return false;
        }
        $scheme = strtolower($parts['scheme'] ?? '');
        if ($scheme !== 'http' && $scheme !== 'https') {
            return false;
        }
        if (!isset($parts['host']) || $parts['host'] === '') {
            return false;
        }
        if (
            isset($parts['user']) || isset($parts['pass'])
            || isset($parts['query']) || isset($parts['fragment'])
        ) {
            return false;
        }
        if (isset($parts['path']) && $parts['path'] !== '' && $parts['path'] !== '/') {
            return false;
        }
        return true;
    }
}

if (!function_exists('gpu_tuner_exec_webui_link')) {
    function gpu_tuner_exec_webui_link($helper, $dataDir, $configPath)
    {
        $settings = gpu_tuner_exec_read_config($configPath);
        $portText = trim($settings['PORT'] ?? '8765');
        $port = 8765;
        if (preg_match('/^[0-9]{1,5}$/', $portText)) {
            $candidate = (int) $portText;
            if ($candidate >= 1024 && $candidate <= 65535) {
                $port = $candidate;
            }
        }

        $lanIp = '';
        [$status, $stdout, $stderr] = gpu_tuner_exec_run([
            $helper, '--data', $dataDir, 'detect-ip', '--config', $configPath,
        ]);
        if ($status === 0) {
            $candidate = trim($stdout);
            if (filter_var($candidate, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false) {
                $lanIp = $candidate;
            }
        }

        $bindSetting = trim($settings['BIND_IP'] ?? '');
        $listenAddress = $bindSetting !== '' ? $bindSetting : $lanIp;
        $liveHost = $lanIp;
        if ($bindSetting !== '') {
            if (filter_var($bindSetting, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false) {
                $liveHost = $bindSetting === '0.0.0.0' ? $lanIp : $bindSetting;
            }
        }
        $liveUrl = $liveHost !== '' ? 'http://' . $liveHost . ':' . $port . '/' : '';
        $publicUrl = trim($settings['PUBLIC_URL'] ?? '');
        if ($publicUrl !== '' && !gpu_tuner_exec_valid_public_url($publicUrl)) {
            $publicUrl = '';
        }
        return [
            'lan_ip' => $lanIp,
            'bind_ip' => $listenAddress,
            'port' => $port,
            'public_url' => $publicUrl,
            'live_url' => $liveUrl,
            'webui_url' => $publicUrl !== '' ? $publicUrl : $liveUrl,
        ];
    }
}

if (!function_exists('gpu_tuner_exec_log_tail')) {
    function gpu_tuner_exec_log_tail($path, $max_lines = 200, $max_bytes = 262144)
    {
        $size = @filesize($path);
        if (!is_int($size) || $size <= 0) {
            return '';
        }
        $handle = @fopen($path, 'rb');
        if (!is_resource($handle)) {
            return '';
        }
        try {
            $read = min($size, $max_bytes);
            if ($read <= 0 || fseek($handle, -$read, SEEK_END) !== 0) {
                return '';
            }
            $raw = stream_get_contents($handle, $read);
            if (!is_string($raw) || $raw === '') {
                return '';
            }
            if ($read < $size) {
                $first_newline = strpos($raw, "\n");
                if ($first_newline !== false) {
                    $raw = substr($raw, $first_newline + 1);
                } else {
                    return '';
                }
            }
            $lines = preg_split('/\r?\n/', rtrim($raw, "\r\n"));
            if (!is_array($lines)) {
                return '';
            }
            if (count($lines) > $max_lines) {
                $lines = array_slice($lines, -$max_lines);
            }
            return implode("\n", $lines) . "\n";
        } finally {
            fclose($handle);
        }
    }
}

if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
    header('Allow: POST');
    gpu_tuner_exec_json(405, ['ok' => false, 'error' => 'POST required']);
}

$gpuTunerExpectedToken = gpu_tuner_exec_csrf_token($gpuTunerVarIni);
$gpuTunerProvidedToken = $_POST['gpu_tuner_csrf'] ?? $_POST['csrf_token'] ?? ($_SERVER['HTTP_X_CSRF_TOKEN'] ?? null);
if (
    !is_string($gpuTunerProvidedToken)
    || !is_string($gpuTunerExpectedToken)
    || $gpuTunerExpectedToken === ''
    || !hash_equals($gpuTunerExpectedToken, $gpuTunerProvidedToken)
) {
    gpu_tuner_exec_json(403, ['ok' => false, 'error' => 'Invalid CSRF token']);
}

$gpuTunerAction = $_POST['action'] ?? null;
if (!is_string($gpuTunerAction) || !in_array($gpuTunerAction, [
    'status', 'start', 'stop', 'restart', 'set-password', 'logs',
], true)) {
    gpu_tuner_exec_json(400, ['ok' => false, 'error' => 'Unknown action']);
}

if ($gpuTunerAction === 'status') {
    [$status, $stdout, $stderr] = gpu_tuner_exec_run([$gpuTunerRcScript, 'status']);
    $text = trim($stdout . ($stderr !== '' ? "\n" . $stderr : ''));
    $webui = gpu_tuner_exec_webui_link($gpuTunerHelper, $gpuTunerDataDir, $gpuTunerConfigFile);
    gpu_tuner_exec_json(200, [
        'ok' => true,
        'running' => $status === 0,
        'status' => $text,
        'password_set' => is_file(
            rtrim($gpuTunerDataDir, '/') . '/ui/.config/gpu-tuner/password.hash'
        ),
        'webui_url' => $webui['webui_url'],
        'live_url' => $webui['live_url'],
        'lan_ip' => $webui['lan_ip'],
        'bind_ip' => $webui['bind_ip'],
        'port' => $webui['port'],
        'public_url' => $webui['public_url'],
    ]);
}

if (in_array($gpuTunerAction, ['start', 'stop', 'restart'], true)) {
    [$status, $stdout, $stderr] = gpu_tuner_exec_run([$gpuTunerRcScript, $gpuTunerAction]);
    $output = trim($stdout . ($stderr !== '' ? "\n" . $stderr : ''));
    gpu_tuner_exec_json(200, [
        'ok' => $status === 0,
        'action' => $gpuTunerAction,
        'output' => $output,
    ]);
}

if ($gpuTunerAction === 'set-password') {
    $password = $_POST['password'] ?? null;
    $confirm = $_POST['confirm'] ?? null;
    if (!is_string($password) || !is_string($confirm)) {
        gpu_tuner_exec_json(400, ['ok' => false, 'error' => 'Password and confirmation are required']);
    }
    if (!hash_equals($password, $confirm)) {
        gpu_tuner_exec_json(400, ['ok' => false, 'error' => 'Passwords do not match']);
    }
    if (strlen($password) < 12 || strlen($password) > 1024) {
        gpu_tuner_exec_json(400, ['ok' => false, 'error' => 'Password must contain 12 to 1024 characters']);
    }
    if (strpos($password, "\0") !== false) {
        gpu_tuner_exec_json(400, ['ok' => false, 'error' => 'Password must not contain NUL characters']);
    }
    [$status, $stdout, $stderr] = gpu_tuner_exec_run(
        [$gpuTunerHelper, '--data', $gpuTunerDataDir, 'set-password'],
        $password
    );
    if ($status !== 0) {
        $error = trim($stderr);
        if ($error === '') {
            $error = trim($stdout);
        }
        if ($error === '') {
            $error = 'Password could not be updated';
        }
        gpu_tuner_exec_json(400, ['ok' => false, 'error' => $error]);
    }
    $message = trim($stdout);
    if ($message === '') {
        $message = 'WebUI password updated. Existing browser sessions must sign in again.';
    }
    gpu_tuner_exec_json(200, ['ok' => true, 'message' => $message]);
}

// logs
gpu_tuner_exec_json(200, [
    'ok' => true,
    'logs' => gpu_tuner_exec_log_tail($gpuTunerLogFile),
]);
