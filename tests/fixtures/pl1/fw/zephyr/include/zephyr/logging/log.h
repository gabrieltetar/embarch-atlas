#ifndef ZEPHYR_LOGGING_LOG_H_
#define ZEPHYR_LOGGING_LOG_H_

#include <zephyr/kernel.h>

#define LOG_LEVEL_ERR 1U
#define LOG_LEVEL_WRN 2U
#define LOG_LEVEL_INF 3U
#define LOG_LEVEL_DBG 4U

struct log_source_const_data {
	const char *name;
	uint8_t level;
};

void z_log_msg_simple_create_0(const void *source, uint32_t level, const char *fmt);
void z_log_msg_simple_create_1(const void *source, uint32_t level, const char *fmt, uint32_t arg);

#define LOG_MODULE_REGISTER(_name) \
	static const struct log_source_const_data log_const_##_name \
		__attribute__((section("._log_const.static.log_const_" #_name), used)) = { \
		.name = #_name, \
		.level = LOG_LEVEL_INF, \
	}; \
	static const struct log_source_const_data *const __log_current_const_data = &log_const_##_name

#define Z_LOG_PICK(_0, _1, _name, ...) _name
#define Z_LOG(_level, ...) \
	Z_LOG_PICK(__VA_ARGS__, z_log_msg_simple_create_1, z_log_msg_simple_create_0, ~) \
	(__log_current_const_data, _level, __VA_ARGS__)

#define LOG_ERR(...) Z_LOG(LOG_LEVEL_ERR, __VA_ARGS__)
#define LOG_WRN(...) Z_LOG(LOG_LEVEL_WRN, __VA_ARGS__)
#define LOG_INF(...) Z_LOG(LOG_LEVEL_INF, __VA_ARGS__)
#define LOG_DBG(...) Z_LOG(LOG_LEVEL_DBG, __VA_ARGS__)

#endif
