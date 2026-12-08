#include <zephyr/drivers/timer/system_timer.h>

#define SYSTICK_CVR_ADDR 0xE000E018U
#define SYSTICK_RELOAD 0x00FFFFFFU

static volatile uint32_t last_load = SYSTICK_RELOAD;

uint32_t sys_clock_elapsed(void)
{
	return last_load - *(volatile uint32_t *)SYSTICK_CVR_ADDR;
}
