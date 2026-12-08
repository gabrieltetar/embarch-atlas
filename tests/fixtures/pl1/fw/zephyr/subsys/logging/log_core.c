#include <zephyr/logging/log.h>

#define LOG_RING_WORDS 64U

static uint32_t log_ring[LOG_RING_WORDS];
static uint32_t log_head;
static uint32_t log_dropped;

static void z_log_put(const void *source, uint32_t level, const char *fmt, uint32_t arg)
{
	if (log_head + 4U > LOG_RING_WORDS) {
		log_dropped++;
		return;
	}
	log_ring[log_head++] = (uint32_t)source;
	log_ring[log_head++] = level;
	log_ring[log_head++] = (uint32_t)fmt;
	log_ring[log_head++] = arg;
}

void z_log_msg_simple_create_0(const void *source, uint32_t level, const char *fmt)
{
	z_log_put(source, level, fmt, 0U);
}

void z_log_msg_simple_create_1(const void *source, uint32_t level, const char *fmt, uint32_t arg)
{
	z_log_put(source, level, fmt, arg);
}
