#include <zephyr/logging/log.h>
#include <pl1.h>

LOG_MODULE_REGISTER(ph_cal);

#define PH_CAL_OFFSET_MILLI 7000
#define PH_CAL_SLOPE_UV 59160

int32_t ph_cal_apply(int32_t raw)
{
	LOG_DBG("cal raw %u", (uint32_t)raw);
	return PH_CAL_OFFSET_MILLI - (raw * 1000) / PH_CAL_SLOPE_UV;
}
