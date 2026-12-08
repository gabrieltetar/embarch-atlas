#ifndef ZEPHYR_DRIVERS_TIMER_SYSTEM_TIMER_H_
#define ZEPHYR_DRIVERS_TIMER_SYSTEM_TIMER_H_

#include <zephyr/kernel.h>

uint32_t sys_clock_elapsed(void);
int64_t sys_clock_tick_get(void);

#endif
