<?php
// Local fake WordPress/CRM only: no network, credentials or actual leads.
define('ABSPATH', __DIR__);
define('GL_APP_LEAD_API_URL', 'https://example.invalid/api/integrations/leads/');
define('GL_APP_LEAD_API_KEY', 'fake-test-key');
define('HOUR_IN_SECONDS', 3600);
function add_action(...$args) {}
function wp_http_validate_url($url) { return $url; }
function wp_parse_url($url, $part) { return parse_url($url, $part); }
function get_transient($key) { return false; }
function set_transient(...$args) {}
function sanitize_text_field($value) { return trim(strip_tags($value)); }
function esc_url_raw($url) { return $url; }
function wp_json_encode($data, $flags = 0) { return json_encode($data, $flags); }
function is_wp_error($value) { return $value instanceof WP_Error; }
function wp_remote_retrieve_response_code($r) { return $r['status']; }
function wp_remote_retrieve_body($r) { return json_encode($r['body']); }
function wp_safe_remote_post($url, $args) {
    $GLOBALS['calls']++;
    $GLOBALS['payload'] = json_decode($args['body'], true);
    return $GLOBALS['reply'];
}
class WP_REST_Request {
    public function __construct(private array $data) {}
    public function get_param($key) { return $this->data[$key] ?? null; }
}
class WP_Error {
    public function __construct(public $code, public $message, public $data) {}
}
function check($condition, $message) {
    if (!$condition) { fwrite(STDERR, "FAIL: $message\n"); exit(1); }
}
require __DIR__ . '/greenlife-start-slimming.php';
$base = ['mobile'=>'09121234567','name'=>'Synthetic test','external_id'=>'example-12345',
         'branch'=>'niavaran','contact_consent'=>'1','utm_source'=>'instagram'];
$calls = 0;
foreach (['branch'=>'other','contact_consent'=>'0','mobile'=>'invalid'] as $key=>$val) {
    $result = greenlife_start_slimming_submit(new WP_REST_Request(array_replace($base, [$key=>$val])));
    check(is_wp_error($result), "Reject invalid $key");
}
check($calls === 0, 'Invalid requests never reach CRM');
foreach ([['ok'=>true], ['ok'=>true,'lead_id'=>0], ['ok'=>true,'lead_id'=>'registered'],
          ['ok'=>false,'lead_id'=>42], ['lead_id'=>42]] as $body) {
    $reply = ['status'=>201,'body'=>$body];
    check(is_wp_error(greenlife_start_slimming_submit(new WP_REST_Request($base))), 'Reject unconfirmed response');
}
$reply = ['status'=>201,'body'=>['ok'=>true,'lead_id'=>42]];
$result = greenlife_start_slimming_submit(new WP_REST_Request($base));
check($result === ['ok'=>true,'lead_id'=>42], 'Positive integer receipt accepted');
check($payload['branch']==='niavaran' && $payload['contact_consent']===true &&
      $payload['utm_source']==='instagram' && $payload['form_id']==='greenlife-start-slimming-v2',
      'Branch consent UTM and v2 marker forwarded');
$reply = ['status'=>200,'body'=>['ok'=>true,'lead_id'=>42,'duplicate'=>true]];
check(greenlife_start_slimming_submit(new WP_REST_Request($base))['lead_id']===42, 'CRM retry receipt accepted');
echo "All fake bridge tests passed\n";
