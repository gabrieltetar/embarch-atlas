#include <zephyr/kernel.h>

void z_impl_k_timer_start(struct k_timer *timer, k_timeout_t duration, k_timeout_t period)
{
	timer->period = period;
	timer->timeout.dticks = duration.ticks;
}

void z_timer_expiration_handler(struct k_timer *timer)
{
	if (timer->expiry_fn != NULL) {
		timer->expiry_fn(timer);
	}
}
