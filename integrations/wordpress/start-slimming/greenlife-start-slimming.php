<?php
/**
 * Plugin Name: GreenLife Start Slimming Bridge
 * Description: Forwards the homepage slimming form to the GreenLife Staff App.
 * Version: 1.1.0
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('rest_api_init', function () {
    register_rest_route('greenlife/v1', '/start-slimming', array(
        'methods' => 'POST',
        'callback' => 'greenlife_start_slimming_submit',
        'permission_callback' => '__return_true',
    ));
    register_rest_route('greenlife/v1', '/start-slimming-status', array(
        'methods' => 'GET',
        'callback' => function () {
            return array(
                'configured' => defined('GL_APP_LEAD_API_URL') && defined('GL_APP_LEAD_API_KEY')
                    && (bool) GL_APP_LEAD_API_URL && (bool) GL_APP_LEAD_API_KEY,
            );
        },
        'permission_callback' => function () {
            return current_user_can('manage_options');
        },
    ));
});

function greenlife_start_slimming_submit(WP_REST_Request $request) {
    if (!defined('GL_APP_LEAD_API_URL') || !defined('GL_APP_LEAD_API_KEY')
        || !GL_APP_LEAD_API_URL || !GL_APP_LEAD_API_KEY
        || !wp_http_validate_url(GL_APP_LEAD_API_URL)
        || wp_parse_url(GL_APP_LEAD_API_URL, PHP_URL_SCHEME) !== 'https') {
        return new WP_Error('app_not_configured', 'اتصال اپ هنوز آماده نیست.', array('status' => 503));
    }

    // Hidden field blocks simple form bots without exposing an authentication key to visitors.
    if (trim((string) $request->get_param('website')) !== '') {
        return new WP_Error('invalid_request', 'درخواست نامعتبر است.', array('status' => 400));
    }

    $mobile = preg_replace('/\D+/', '', (string) $request->get_param('mobile'));
    if (!preg_match('/^09\d{9}$/', $mobile)) {
        return new WP_Error('invalid_mobile', 'شماره موبایل معتبر نیست.', array('status' => 400));
    }

    $branch = (string) $request->get_param('branch');
    if (!in_array($branch, array('niavaran', 'pounak'), true)) {
        return new WP_Error('invalid_branch', 'شعبه را انتخاب کنید.', array('status' => 400));
    }
    if (!in_array($request->get_param('contact_consent'), array('1', true), true)) {
        return new WP_Error('consent_required', 'رضایت تماس الزامی است.', array('status' => 400));
    }
    $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? '');
    $rate_key = 'gl_lead_rate_' . md5($ip);
    $attempts = (int) get_transient($rate_key);
    if ($attempts >= 10) {
        return new WP_Error('rate_limited', 'لطفاً بعداً دوباره تلاش کنید.', array('status' => 429));
    }
    set_transient($rate_key, $attempts + 1, HOUR_IN_SECONDS);

    $external_id = sanitize_text_field((string) $request->get_param('external_id'));
    if (!preg_match('/^[a-zA-Z0-9-]{10,80}$/', $external_id)) {
        return new WP_Error('invalid_request', 'شناسه درخواست معتبر نیست.', array('status' => 400));
    }
    // CRM owns idempotency; never trust a cached success without a confirmed receipt.
    $text_fields = array('name', 'source', 'source_name', 'service', 'notes', 'form_id',
        'form_name', 'cta_label', 'page_title', 'utm_source', 'utm_medium',
        'utm_campaign', 'utm_content', 'utm_term');
    $data = array('mobile' => $mobile, 'external_id' => $external_id, 'branch' => $branch, 'contact_consent' => true);
    foreach ($text_fields as $field) {
        $data[$field] = mb_substr(sanitize_text_field((string) $request->get_param($field)), 0, $field === 'notes' ? 2000 : 250);
    }
    foreach (array('page_url', 'landing_page', 'referrer_url') as $field) {
        $data[$field] = esc_url_raw((string) $request->get_param($field));
    }
    $data['source'] = 'website';
    $data['source_name'] = 'سایت گرین‌لایف – استارت لاغری';
    $data['form_id'] = 'greenlife-start-slimming-v2';
    $data['campaign_id'] = 'start-slimming-tehran';
    if (trim($data['name']) === '') {
        return new WP_Error('name_required', 'نام را وارد کنید.', array('status' => 400));
    }

    $auth_header = defined('GL_APP_LEAD_AUTH_HEADER') ? GL_APP_LEAD_AUTH_HEADER : 'X-API-Key';
    $auth_prefix = defined('GL_APP_LEAD_AUTH_PREFIX') ? GL_APP_LEAD_AUTH_PREFIX : '';
    $response = wp_safe_remote_post(GL_APP_LEAD_API_URL, array(
        'timeout' => 15,
        'redirection' => 0,
        'headers' => array(
            'Content-Type' => 'application/json; charset=utf-8',
            'Accept' => 'application/json',
            $auth_header => $auth_prefix . GL_APP_LEAD_API_KEY,
        ),
        'body' => wp_json_encode($data, JSON_UNESCAPED_UNICODE),
    ));
    if (is_wp_error($response)) {
        return new WP_Error('app_unavailable', 'ثبت درخواست انجام نشد. لطفاً دوباره تلاش کنید.', array('status' => 502));
    }

    $status = (int) wp_remote_retrieve_response_code($response);
    $result = json_decode((string) wp_remote_retrieve_body($response), true);
    if (!in_array($status, array(200, 201), true) || !is_array($result)
        || ($result['ok'] ?? false) !== true || !empty($result['error'])
        || !isset($result['lead_id']) || !is_int($result['lead_id']) || $result['lead_id'] <= 0) {
        return new WP_Error('app_unconfirmed', 'ثبت درخواست تأیید نشد. لطفاً با کلینیک تماس بگیرید.', array('status' => 502));
    }
    return array('ok' => true, 'lead_id' => $result['lead_id']);
}
