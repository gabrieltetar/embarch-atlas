#include <zephyr/kernel.h>
#include <zephyr/drivers/timer/system_timer.h>

static int64_t curr_tick;

int64_t sys_clock_tick_get(void)
{
	return curr_tick + (int64_t)sys_clock_elapsed();
}

int64_t z_impl_k_uptime_ticks(void)
{
	return sys_clock_tick_get();
}
