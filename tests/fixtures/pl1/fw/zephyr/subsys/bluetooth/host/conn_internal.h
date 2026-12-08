#ifndef ZEPHYR_SUBSYS_BLUETOOTH_HOST_CONN_INTERNAL_H_
#define ZEPHYR_SUBSYS_BLUETOOTH_HOST_CONN_INTERNAL_H_

#include <zephyr/kernel.h>

void bt_conn_sm_init(void);
void bt_conn_sm_process(uint32_t events);

#endif
