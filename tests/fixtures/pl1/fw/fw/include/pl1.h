#ifndef PL1_H_
#define PL1_H_

#include <zephyr/kernel.h>
#include <zephyr/zbus.h>

struct ph_reading {
	int32_t ph_milli;
	uint32_t seq;
};

struct batt_msg {
	int32_t charge_ua;
	bool low;
};

extern struct k_msgq ph_readings;
extern const struct zbus_channel batt_chan;

int32_t ph_cal_apply(int32_t raw);
void ph_logger_start(void);
void ph_logger_stop(void);
void ble_svc_start(void);
void pl1_sm_run(void);

#endif
