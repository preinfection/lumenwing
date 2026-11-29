/*
 * network_additions.h — Public & internal declarations for Network.framework gap stubs
 *
 * Implements the C nw_* runtime (endpoints, parameters, TCP/TLS/framer options,
 * protocol stacks, content contexts, frames, arrays, paths, path monitors,
 * connections, listeners, browsers, data transfer reports, errors) and the
 * Swift Network.framework resilient ABI overlay required by Xcode 27.2.
 *
 * Builds cleanly on both:
 *   - Linux x86-64 host (clang -shared -fdollars-in-identifiers)
 *   - Apple Silicon ARM64 Mach-O (-target arm64-apple-macos11 -ffreestanding)
 */

#ifndef LUMENWING_NETWORK_ADDITIONS_H
#define LUMENWING_NETWORK_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NW_EXPORT __attribute__((visibility("default")))

#if defined(__clang__)
#define NW_SWIFTCALL         __attribute__((swiftcall))
#define NW_SWIFT_CONTEXT     __attribute__((swift_context))
#define NW_SWIFT_INDIRECT    __attribute__((swift_indirect_result))
#define NW_SWIFT_ERROR       __attribute__((swift_error_result))
#else
#define NW_SWIFTCALL
#define NW_SWIFT_CONTEXT
#define NW_SWIFT_INDIRECT
#define NW_SWIFT_ERROR
#endif

/* -------------------------------------------------------------------------
 * Opaque Darwin / Dispatch / Network Object Handles
 * ------------------------------------------------------------------------- */

typedef void *dispatch_queue_t;
typedef void *dispatch_data_t;
typedef void *dispatch_block_t;

typedef struct nw_object_s                  *nw_object_t;
typedef struct nw_array_s                   *nw_array_t;
typedef struct nw_frame_s                   *nw_frame_t;
typedef struct nw_endpoint_s                *nw_endpoint_t;
typedef struct nw_interface_s               *nw_interface_t;
typedef struct nw_parameters_s              *nw_parameters_t;
typedef struct nw_protocol_definition_s     *nw_protocol_definition_t;
typedef struct nw_protocol_options_s        *nw_protocol_options_t;
typedef struct nw_protocol_metadata_s       *nw_protocol_metadata_t;
typedef struct nw_protocol_stack_s          *nw_protocol_stack_t;
typedef struct nw_content_context_s         *nw_content_context_t;
typedef struct nw_context_s                 *nw_context_t;
typedef struct nw_connection_s              *nw_connection_t;
typedef struct nw_listener_s                *nw_listener_t;
typedef struct nw_path_s                    *nw_path_t;
typedef struct nw_path_monitor_s            *nw_path_monitor_t;
typedef struct nw_data_transfer_report_s    *nw_data_transfer_report_t;
typedef struct nw_establishment_report_s    *nw_establishment_report_t;
typedef struct nw_error_s                   *nw_error_t;
typedef struct nw_framer_s                  *nw_framer_t;
typedef struct nw_framer_message_s          *nw_framer_message_t;
typedef struct nw_browse_descriptor_s       *nw_browse_descriptor_t;
typedef struct nw_browser_s                 *nw_browser_t;
typedef struct nw_txt_record_s              *nw_txt_record_t;

/* Generic block/callback pointer types (works with or without -fblocks) */
typedef void *nw_parameters_configure_protocol_block_t;
typedef void *nw_connection_state_changed_handler_t;
typedef void *nw_connection_receive_completion_t;
typedef void *nw_connection_send_completion_t;
typedef void *nw_listener_state_changed_handler_t;
typedef void *nw_listener_new_connection_handler_t;
typedef void *nw_path_monitor_update_handler_t;
typedef void *nw_data_transfer_report_collect_block_t;
typedef void *nw_framer_start_handler_t;
typedef void *nw_framer_input_handler_t;
typedef void *nw_framer_output_handler_t;
typedef void *nw_framer_parse_completion_t;
typedef void (*nw_framer_message_dispose_value_t)(void *value);
typedef bool (*nw_array_applier_fn_t)(size_t index, nw_object_t object);

/* -------------------------------------------------------------------------
 * Apple SDK Enumerations (matching MacOSX.sdk Network headers)
 * ------------------------------------------------------------------------- */

typedef enum {
    nw_connection_state_invalid   = 0,
    nw_connection_state_waiting   = 1,
    nw_connection_state_preparing = 2,
    nw_connection_state_ready     = 3,
    nw_connection_state_failed    = 4,
    nw_connection_state_cancelled = 5,
} nw_connection_state_t;

typedef enum {
    nw_listener_state_invalid   = 0,
    nw_listener_state_waiting   = 1,
    nw_listener_state_ready     = 2,
    nw_listener_state_failed    = 3,
    nw_listener_state_cancelled = 4,
} nw_listener_state_t;

typedef enum {
    nw_path_status_invalid     = 0,
    nw_path_status_satisfied   = 1,
    nw_path_status_unsatisfied = 2,
    nw_path_status_satisfiable = 3,
} nw_path_status_t;

typedef enum {
    nw_path_unsatisfied_reason_not_available        = 0,
    nw_path_unsatisfied_reason_cellular_denied      = 1,
    nw_path_unsatisfied_reason_wifi_denied          = 2,
    nw_path_unsatisfied_reason_local_network_denied = 3,
    nw_path_unsatisfied_reason_vpn_inactive         = 4,
} nw_path_unsatisfied_reason_t;

typedef enum {
    nw_error_domain_invalid    = 0,
    nw_error_domain_posix      = 1,
    nw_error_domain_dns        = 2,
    nw_error_domain_tls        = 3,
    nw_error_domain_wifi_aware = 4,
} nw_error_domain_t;

typedef enum {
    nw_endpoint_type_invalid         = 0,
    nw_endpoint_type_address         = 1,
    nw_endpoint_type_host            = 2,
    nw_endpoint_type_bonjour_service = 3,
    nw_endpoint_type_url             = 4,
} nw_endpoint_type_t;

typedef enum {
    nw_interface_type_other    = 0,
    nw_interface_type_wifi     = 1,
    nw_interface_type_cellular = 2,
    nw_interface_type_wired    = 3,
    nw_interface_type_loopback = 4,
} nw_interface_type_t;

typedef enum {
    nw_framer_start_result_ready          = 1,
    nw_framer_start_result_will_mark_ready = 2,
} nw_framer_start_result_t;

/* -------------------------------------------------------------------------
 * Global Network.framework Constants
 * ------------------------------------------------------------------------- */

NW_EXPORT extern const nw_connection_send_completion_t _nw_connection_send_idempotent_content;
NW_EXPORT extern const nw_content_context_t            _nw_content_context_final_send;
NW_EXPORT extern const nw_content_context_t            _nw_content_context_default_message;
NW_EXPORT extern const nw_content_context_t            _nw_content_context_default_stream;
NW_EXPORT extern const uint32_t                        _nw_data_transfer_report_all_paths;
NW_EXPORT extern const nw_parameters_configure_protocol_block_t _nw_parameters_configure_protocol_default_configuration;
NW_EXPORT extern const nw_parameters_configure_protocol_block_t _nw_parameters_configure_protocol_disable;

NW_EXPORT extern const nw_content_context_t NW_CONNECTION_DEFAULT_MESSAGE_CONTEXT;
NW_EXPORT extern const nw_content_context_t NW_CONNECTION_DEFAULT_STREAM_CONTEXT;
NW_EXPORT extern const nw_content_context_t NW_CONNECTION_FINAL_MESSAGE_CONTEXT;

#define NW_CONNECTION_SEND_IDEMPOTENT_CONTENT (_nw_connection_send_idempotent_content)
#define NW_ALL_PATHS                          (_nw_data_transfer_report_all_paths)
#define NW_PARAMETERS_DEFAULT_CONFIGURATION   (_nw_parameters_configure_protocol_default_configuration)
#define NW_PARAMETERS_DISABLE_PROTOCOL        (_nw_parameters_configure_protocol_disable)

/* -------------------------------------------------------------------------
 * C API Prototypes — Object Lifecycle, Array & Frame
 * ------------------------------------------------------------------------- */

NW_EXPORT void *nw_retain(void *obj);
NW_EXPORT void  nw_release(void *obj);
NW_EXPORT uint32_t nw_stub_get_refcount(const void *obj);

/* nw_array */
NW_EXPORT nw_array_t  nw_array_create(void);
NW_EXPORT void        nw_array_append(nw_array_t array, nw_object_t object);
NW_EXPORT size_t      nw_array_get_count(nw_array_t array);
NW_EXPORT nw_object_t nw_array_get_object_at_index(nw_array_t array, size_t index);
NW_EXPORT bool        nw_array_contains_object(nw_array_t array, nw_object_t object);
NW_EXPORT void        nw_array_apply_c(nw_array_t array, nw_array_applier_fn_t applier);

/* nw_frame */
NW_EXPORT nw_frame_t   nw_frame_create(size_t length);
NW_EXPORT nw_frame_t   nw_frame_create_external(const void *buffer, size_t length);
NW_EXPORT uint8_t     *nw_frame_get_buffer(nw_frame_t frame, size_t *out_length);
NW_EXPORT const void  *nw_frame_unclaimed_bytes(nw_frame_t frame, size_t *out_length);
NW_EXPORT uint32_t     nw_frame_unclaimed_length(nw_frame_t frame);
NW_EXPORT uint32_t     nw_frame_effective_length(nw_frame_t frame);
NW_EXPORT bool         nw_frame_claim(nw_frame_t frame, uint32_t length);
NW_EXPORT void         nw_frame_unclaim(nw_frame_t frame, uint32_t length);
NW_EXPORT void         nw_frame_reset(nw_frame_t frame);
NW_EXPORT bool         nw_frame_check_validity(nw_frame_t frame);
NW_EXPORT void         nw_frame_collapse(nw_frame_t frame);
NW_EXPORT void         nw_frame_finalize(nw_frame_t frame);
NW_EXPORT void         nw_frame_free_buffer(nw_frame_t frame);

/* -------------------------------------------------------------------------
 * C API Prototypes — Endpoint & Interface
 * ------------------------------------------------------------------------- */

NW_EXPORT nw_endpoint_t      nw_endpoint_create_host(const char *hostname, const char *port);
NW_EXPORT nw_endpoint_t      nw_endpoint_create_host_with_numeric_port(const char *hostname, uint16_t port_host_order);
NW_EXPORT nw_endpoint_t      nw_endpoint_create_url(const char *url);
NW_EXPORT nw_endpoint_t      nw_endpoint_create_bonjour_service(const char *name, const char *type, const char *domain);
NW_EXPORT nw_endpoint_type_t nw_endpoint_get_type(nw_endpoint_t endpoint);
NW_EXPORT const char        *nw_endpoint_get_hostname(nw_endpoint_t endpoint);
NW_EXPORT uint16_t           nw_endpoint_get_port(nw_endpoint_t endpoint);
NW_EXPORT const char        *nw_endpoint_get_url(nw_endpoint_t endpoint);
NW_EXPORT const char        *nw_endpoint_get_bonjour_service_name(nw_endpoint_t endpoint);
NW_EXPORT const char        *nw_endpoint_get_bonjour_service_type(nw_endpoint_t endpoint);
NW_EXPORT const char        *nw_endpoint_get_bonjour_service_domain(nw_endpoint_t endpoint);
NW_EXPORT char              *nw_endpoint_copy_address_string(nw_endpoint_t endpoint);
NW_EXPORT char              *nw_endpoint_copy_port_string(nw_endpoint_t endpoint);
NW_EXPORT const char        *nw_endpoint_get_description(nw_endpoint_t endpoint);

NW_EXPORT nw_interface_t      nw_interface_create_with_name(const char *name, nw_interface_type_t type, uint32_t index);
NW_EXPORT nw_interface_type_t nw_interface_get_type(nw_interface_t interface);
NW_EXPORT const char         *nw_interface_get_name(nw_interface_t interface);
NW_EXPORT uint32_t            nw_interface_get_index(nw_interface_t interface);

/* -------------------------------------------------------------------------
 * C API Prototypes — Protocol Definitions, Options, Stack & Parameters
 * ------------------------------------------------------------------------- */

NW_EXPORT nw_protocol_definition_t nw_protocol_copy_tcp_definition(void);
NW_EXPORT nw_protocol_definition_t nw_protocol_copy_udp_definition(void);
NW_EXPORT nw_protocol_definition_t nw_protocol_copy_tls_definition(void);
NW_EXPORT nw_protocol_definition_t nw_protocol_copy_ip_definition(void);
NW_EXPORT bool                     nw_protocol_definition_is_equal(nw_protocol_definition_t def1, nw_protocol_definition_t def2);

NW_EXPORT nw_protocol_options_t nw_tcp_create_options(void);
NW_EXPORT void nw_tcp_options_set_no_delay(nw_protocol_options_t options, bool no_delay);
NW_EXPORT void nw_tcp_options_set_no_push(nw_protocol_options_t options, bool no_push);
NW_EXPORT void nw_tcp_options_set_no_options(nw_protocol_options_t options, bool no_options);
NW_EXPORT void nw_tcp_options_set_enable_keepalive(nw_protocol_options_t options, bool enable_keepalive);
NW_EXPORT void nw_tcp_options_set_keepalive_count(nw_protocol_options_t options, uint32_t keepalive_count);
NW_EXPORT void nw_tcp_options_set_keepalive_idle_time(nw_protocol_options_t options, uint32_t keepalive_idle_time);
NW_EXPORT void nw_tcp_options_set_keepalive_interval(nw_protocol_options_t options, uint32_t keepalive_interval);
NW_EXPORT void nw_tcp_options_set_connection_timeout(nw_protocol_options_t options, uint32_t connection_timeout);
NW_EXPORT void nw_tcp_options_set_maximum_segment_size(nw_protocol_options_t options, uint32_t maximum_segment_size);

NW_EXPORT nw_protocol_options_t nw_tls_create_options(void);
NW_EXPORT nw_protocol_options_t nw_udp_create_options(void);

NW_EXPORT void nw_protocol_stack_prepend_application_protocol(nw_protocol_stack_t stack, nw_protocol_options_t protocol);
NW_EXPORT void nw_protocol_stack_set_transport_protocol(nw_protocol_stack_t stack, nw_protocol_options_t protocol);
NW_EXPORT nw_protocol_options_t nw_protocol_stack_copy_transport_protocol(nw_protocol_stack_t stack);

NW_EXPORT nw_context_t nw_context_create(const char *identifier);
NW_EXPORT void         nw_context_set_isolate_protocol_stack(nw_context_t context, bool isolate);
NW_EXPORT void         nw_context_set_scheduling_mode(nw_context_t context, uint32_t mode);

NW_EXPORT nw_parameters_t     nw_parameters_create(void);
NW_EXPORT nw_parameters_t     nw_parameters_create_secure_tcp(nw_parameters_configure_protocol_block_t configure_tls,
                                                              nw_parameters_configure_protocol_block_t configure_tcp);
NW_EXPORT nw_parameters_t     nw_parameters_create_secure_udp(nw_parameters_configure_protocol_block_t configure_dtls,
                                                              nw_parameters_configure_protocol_block_t configure_udp);
NW_EXPORT nw_parameters_t     nw_parameters_copy(nw_parameters_t parameters);
NW_EXPORT nw_protocol_stack_t nw_parameters_copy_default_protocol_stack(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_set_local_endpoint(nw_parameters_t parameters, nw_endpoint_t local_endpoint);
NW_EXPORT nw_endpoint_t       nw_parameters_copy_local_endpoint(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_set_reuse_local_address(nw_parameters_t parameters, bool reuse_local_address);
NW_EXPORT bool                nw_parameters_get_reuse_local_address(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_set_include_peer_to_peer(nw_parameters_t parameters, bool include_p2p);
NW_EXPORT bool                nw_parameters_get_include_peer_to_peer(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_require_interface(nw_parameters_t parameters, nw_interface_t interface);
NW_EXPORT nw_interface_t      nw_parameters_copy_required_interface(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_set_no_delay(nw_parameters_t parameters, bool no_delay);
NW_EXPORT bool                nw_parameters_get_no_delay(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_set_context(nw_parameters_t parameters, nw_context_t context);
NW_EXPORT const char         *nw_parameters_get_account_id(nw_parameters_t parameters);
NW_EXPORT void                nw_parameters_set_account_id(nw_parameters_t parameters, const char *account_id);
NW_EXPORT const uint8_t      *nw_parameters_get_parent_id(nw_parameters_t parameters);

/* -------------------------------------------------------------------------
 * C API Prototypes — Content Context, Framer & Metadata
 * ------------------------------------------------------------------------- */

NW_EXPORT nw_content_context_t   nw_content_context_create(const char *context_identifier);
NW_EXPORT const char            *nw_content_context_get_identifier(nw_content_context_t context);
NW_EXPORT bool                   nw_content_context_get_is_final(nw_content_context_t context);
NW_EXPORT void                   nw_content_context_set_is_final(nw_content_context_t context, bool is_final);
NW_EXPORT void                   nw_content_context_set_metadata_for_protocol(nw_content_context_t context,
                                                                              nw_protocol_metadata_t protocol_metadata);
NW_EXPORT nw_protocol_metadata_t nw_content_context_copy_protocol_metadata(nw_content_context_t context,
                                                                           nw_protocol_definition_t protocol);

NW_EXPORT bool nw_protocol_metadata_is_framer_message(nw_protocol_metadata_t metadata);

NW_EXPORT nw_protocol_definition_t nw_framer_create_definition(const char *identifier,
                                                               uint32_t flags,
                                                               nw_framer_start_handler_t start_handler);
NW_EXPORT nw_protocol_options_t  nw_framer_create_options(nw_protocol_definition_t framer_definition);
NW_EXPORT nw_framer_t            nw_framer_create_instance(nw_protocol_definition_t framer_definition);
NW_EXPORT nw_framer_message_t    nw_framer_message_create(nw_framer_t framer);
NW_EXPORT nw_framer_message_t    nw_framer_protocol_create_message(nw_protocol_definition_t definition);
NW_EXPORT void                   nw_framer_message_set_value(nw_framer_message_t message,
                                                             const char *key,
                                                             void *value,
                                                             nw_framer_message_dispose_value_t dispose_value);
NW_EXPORT void                  *nw_framer_message_get_value_ptr(nw_framer_message_t message, const char *key);
NW_EXPORT bool                   nw_framer_message_access_value(nw_framer_message_t message,
                                                                const char *key,
                                                                void *access_block);
NW_EXPORT void                   nw_framer_set_input_handler(nw_framer_t framer, nw_framer_input_handler_t input_handler);
NW_EXPORT void                   nw_framer_set_output_handler(nw_framer_t framer, nw_framer_output_handler_t output_handler);
NW_EXPORT bool                   nw_framer_parse_input(nw_framer_t framer,
                                                       size_t minimum_incomplete_length,
                                                       size_t maximum_length,
                                                       uint8_t *temp_buffer,
                                                       nw_framer_parse_completion_t parse);
NW_EXPORT bool                   nw_framer_deliver_input_no_copy(nw_framer_t framer,
                                                                 size_t input_length,
                                                                 nw_framer_message_t message,
                                                                 bool is_complete);
NW_EXPORT void                   nw_framer_write_output(nw_framer_t framer,
                                                        const uint8_t *output_buffer,
                                                        size_t output_length);
NW_EXPORT bool                   nw_framer_write_output_no_copy(nw_framer_t framer, size_t output_length);
NW_EXPORT size_t                 nw_framer_get_output_bytes_written(nw_framer_t framer);

/* -------------------------------------------------------------------------
 * C API Prototypes — Path, Path Monitor & Error
 * ------------------------------------------------------------------------- */

NW_EXPORT nw_path_t        nw_path_create_default(void);
NW_EXPORT nw_path_status_t nw_path_get_status(nw_path_t path);
NW_EXPORT bool             nw_path_uses_interface_type(nw_path_t path, nw_interface_type_t interface_type);
NW_EXPORT bool             nw_path_has_ipv4(nw_path_t path);
NW_EXPORT bool             nw_path_has_ipv6(nw_path_t path);
NW_EXPORT bool             nw_path_has_dns(nw_path_t path);
NW_EXPORT bool             nw_path_is_expensive(nw_path_t path);
NW_EXPORT bool             nw_path_is_constrained(nw_path_t path);
NW_EXPORT nw_endpoint_t    nw_path_copy_effective_local_endpoint(nw_path_t path);
NW_EXPORT nw_endpoint_t    nw_path_copy_effective_remote_endpoint(nw_path_t path);
NW_EXPORT nw_parameters_t  nw_path_copy_parameters(nw_path_t path);
NW_EXPORT nw_path_t        nw_path_copy_path_for_client(const uint8_t *client_uuid);

NW_EXPORT nw_path_monitor_t nw_path_monitor_create(void);
NW_EXPORT nw_path_monitor_t nw_path_monitor_create_with_type(nw_interface_type_t required_interface_type);
NW_EXPORT void              nw_path_monitor_set_queue(nw_path_monitor_t monitor, dispatch_queue_t queue);
NW_EXPORT void              nw_path_monitor_set_update_handler(nw_path_monitor_t monitor,
                                                               nw_path_monitor_update_handler_t update_handler);
NW_EXPORT void              nw_path_monitor_start(nw_path_monitor_t monitor);
NW_EXPORT void              nw_path_monitor_cancel(nw_path_monitor_t monitor);
NW_EXPORT nw_path_t         nw_path_monitor_copy_current_path(nw_path_monitor_t monitor);

NW_EXPORT nw_error_t        nw_error_create_posix(int code);
NW_EXPORT nw_error_t        nw_error_create_dns(int code);
NW_EXPORT nw_error_t        nw_error_create_tls(int code);
NW_EXPORT nw_error_domain_t nw_error_get_error_domain(nw_error_t error);
NW_EXPORT int               nw_error_get_error_code(nw_error_t error);

/* -------------------------------------------------------------------------
 * C API Prototypes — Connection, Data Transfer Report, Listener & Browser
 * ------------------------------------------------------------------------- */

NW_EXPORT nw_connection_t       nw_connection_create(nw_endpoint_t endpoint, nw_parameters_t parameters);
NW_EXPORT nw_connection_t       nw_connection_create_with_connected_socket_and_parameters(int connected_socket,
                                                                                          nw_parameters_t parameters);
NW_EXPORT nw_endpoint_t         nw_connection_copy_endpoint(nw_connection_t connection);
NW_EXPORT nw_parameters_t       nw_connection_copy_parameters(nw_connection_t connection);
NW_EXPORT nw_path_t             nw_connection_copy_current_path(nw_connection_t connection);
NW_EXPORT void                  nw_connection_set_queue(nw_connection_t connection, dispatch_queue_t queue);
NW_EXPORT void                  nw_connection_set_state_changed_handler(nw_connection_t connection,
                                                                        nw_connection_state_changed_handler_t handler);
NW_EXPORT void                  nw_connection_start(nw_connection_t connection);
NW_EXPORT void                  nw_connection_cancel(nw_connection_t connection);
NW_EXPORT void                  nw_connection_force_cancel(nw_connection_t connection);
NW_EXPORT nw_connection_state_t nw_connection_get_state(nw_connection_t connection);
NW_EXPORT const char           *nw_connection_state_to_string(nw_connection_state_t state);
NW_EXPORT void                  nw_connection_batch(nw_connection_t connection, dispatch_block_t batch_block);
NW_EXPORT void                  nw_connection_send(nw_connection_t connection,
                                                   dispatch_data_t content,
                                                   nw_content_context_t context,
                                                   bool is_complete,
                                                   nw_connection_send_completion_t completion);
NW_EXPORT void                  nw_connection_send_bytes(nw_connection_t connection,
                                                         const void *bytes,
                                                         size_t length,
                                                         nw_content_context_t context,
                                                         bool is_complete);
NW_EXPORT void                  nw_connection_receive(nw_connection_t connection,
                                                      uint32_t minimum_incomplete_length,
                                                      uint32_t maximum_length,
                                                      nw_connection_receive_completion_t completion);
NW_EXPORT void                  nw_connection_receive_message(nw_connection_t connection,
                                                              nw_connection_receive_completion_t completion);
NW_EXPORT size_t                nw_connection_read_loopback(nw_connection_t connection,
                                                            void *out_buf,
                                                            size_t max_len);

NW_EXPORT nw_data_transfer_report_t nw_connection_create_new_data_transfer_report(nw_connection_t connection);
NW_EXPORT void                      nw_data_transfer_report_collect(nw_data_transfer_report_t report,
                                                                    dispatch_queue_t queue,
                                                                    nw_data_transfer_report_collect_block_t collect_block);
NW_EXPORT uint64_t nw_data_transfer_report_get_sent_ip_packet_count(nw_data_transfer_report_t report, uint32_t path_index);
NW_EXPORT uint64_t nw_data_transfer_report_get_received_ip_packet_count(nw_data_transfer_report_t report, uint32_t path_index);
NW_EXPORT uint64_t nw_data_transfer_report_get_sent_transport_byte_count(nw_data_transfer_report_t report, uint32_t path_index);
NW_EXPORT uint64_t nw_data_transfer_report_get_received_transport_byte_count(nw_data_transfer_report_t report, uint32_t path_index);
NW_EXPORT uint64_t nw_data_transfer_report_get_sent_transport_retransmitted_byte_count(nw_data_transfer_report_t report, uint32_t path_index);

NW_EXPORT nw_listener_t       nw_listener_create(nw_parameters_t parameters);
NW_EXPORT nw_listener_t       nw_listener_create_with_port(const char *port, nw_parameters_t parameters);
NW_EXPORT void                nw_listener_set_queue(nw_listener_t listener, dispatch_queue_t queue);
NW_EXPORT void                nw_listener_set_state_changed_handler(nw_listener_t listener,
                                                                    nw_listener_state_changed_handler_t handler);
NW_EXPORT void                nw_listener_set_new_connection_handler(nw_listener_t listener,
                                                                     nw_listener_new_connection_handler_t handler);
NW_EXPORT uint16_t            nw_listener_get_port(nw_listener_t listener);
NW_EXPORT nw_listener_state_t nw_listener_get_state(nw_listener_t listener);
NW_EXPORT void                nw_listener_start(nw_listener_t listener);
NW_EXPORT void                nw_listener_cancel(nw_listener_t listener);

NW_EXPORT nw_browse_descriptor_t nw_browse_descriptor_create_bonjour_service(const char *type, const char *domain);
NW_EXPORT nw_browser_t           nw_browser_create(nw_browse_descriptor_t descriptor, nw_parameters_t parameters);
NW_EXPORT void                   nw_browser_set_queue(nw_browser_t browser, dispatch_queue_t queue);
NW_EXPORT void                   nw_browser_start(nw_browser_t browser);
NW_EXPORT void                   nw_browser_cancel(nw_browser_t browser);

/* -------------------------------------------------------------------------
 * Swift Resilient ABI & Value Witness Table Declarations
 * ------------------------------------------------------------------------- */

typedef struct nw_swift_metadata_s nw_swift_metadata_t;

typedef struct nw_swift_metadata_response {
    const nw_swift_metadata_t *metadata;
    uintptr_t                  state;
} nw_swift_metadata_response_t;

typedef struct nw_swift_string {
    uint64_t word0;
    uint64_t word1;
} nw_swift_string_t;

typedef struct nw_swift_data {
    uint64_t word0;
    uint64_t word1;
} nw_swift_data_t;

typedef struct nw_swift_enum_vwt {
    void    *(*initializeBufferWithCopyOfBuffer)(void *dest, void *src, const nw_swift_metadata_t *self);
    void     (*destroy)(void *object, const nw_swift_metadata_t *self);
    void    *(*initializeWithCopy)(void *dest, void *src, const nw_swift_metadata_t *self);
    void    *(*assignWithCopy)(void *dest, void *src, const nw_swift_metadata_t *self);
    void    *(*initializeWithTake)(void *dest, void *src, const nw_swift_metadata_t *self);
    void    *(*assignWithTake)(void *dest, void *src, const nw_swift_metadata_t *self);
    uint32_t (*getEnumTagSinglePayload)(const void *enumAddr, uint32_t emptyCases, const nw_swift_metadata_t *self);
    void     (*storeEnumTagSinglePayload)(void *enumAddr, uint32_t whichCase, uint32_t emptyCases, const nw_swift_metadata_t *self);
    size_t   size;
    size_t   stride;
    uint32_t flags;
    uint32_t extraInhabitantCount;
    /* Enum value witnesses (offsets 0x58, 0x60, 0x68) */
    uint32_t (*getEnumTag)(const void *src, const nw_swift_metadata_t *self);
    void     (*destructiveProjectEnumData)(void *src, const nw_swift_metadata_t *self);
    void     (*destructiveInjectEnumTag)(void *src, uint32_t tag, const nw_swift_metadata_t *self);
} nw_swift_enum_vwt_t;

typedef struct nw_swift_nominal_desc {
    uint32_t flags;
    int32_t  parent;
    int32_t  name;
    int32_t  accessFunction;
    int32_t  fields;
    uint32_t numFields;
    uint32_t fieldOffsetVectorOffset;
    uint32_t pad;
} nw_swift_nominal_desc_t;

struct nw_swift_metadata_s {
    uintptr_t                      kind;
    const nw_swift_nominal_desc_t *description;
};

typedef struct nw_swift_full_value_metadata {
    const nw_swift_enum_vwt_t *vwt;
    nw_swift_metadata_t        meta;
} nw_swift_full_value_metadata_t;

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_NETWORK_ADDITIONS_H */
