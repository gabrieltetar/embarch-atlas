#include <zephyr/kernel.h>
#include <zephyr/bluetooth/gatt.h>
#include "conn_internal.h"

static struct k_thread rx_thread_data;
K_THREAD_STACK_DEFINE(rx_thread_stack, 2048);
static volatile uint32_t adv_state;

static void rx_thread(void *p1, void *p2, void *p3)
{
	for (;;) {
		adv_state++;
		bt_conn_sm_process(adv_state);
		k_sleep(K_FOREVER);
	}
}

int bt_enable(void *cb)
{
	bt_conn_sm_init();
	(void)k_thread_create(&rx_thread_data, rx_thread_stack, sizeof(rx_thread_stack), rx_thread, NULL, NULL, NULL,
			      -2, 0, K_NO_WAIT);
	return 0;
}

int bt_le_adv_start(const void *param, const void *ad, size_t ad_len)
{
	adv_state = (uint32_t)ad_len;
	return 0;
}
