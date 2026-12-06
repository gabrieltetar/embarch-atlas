#ifndef ZEPHYR_DEVICE_H_
#define ZEPHYR_DEVICE_H_

#include <zephyr/kernel.h>

struct device_state {
	uint8_t init_res;
	bool initialized;
};

struct device {
	const char *name;
	const void *config;
	const void *api;
	struct device_state *state;
	void *data;
};

struct init_entry {
	union {
		int (*sys)(void);
		int (*dev)(const struct device *dev);
	} init_fn;
	const struct device *dev;
};

#define SYS_INIT(init_fn_, level, prio) \
	static const struct init_entry __init_##init_fn_ \
		__attribute__((section(".z_init_" #level "_P_" #prio "_SUB_0_"), used)) = { \
		.init_fn = {.sys = init_fn_}, \
		.dev = NULL, \
	}

#define DEVICE_DT_NAME_GET(ord) __device_dts_ord_##ord
#define DEVICE_DT_GET(ord) (&DEVICE_DT_NAME_GET(ord))

#define DEVICE_DT_DEFINE(ord, init_fn_, data_ptr, cfg_ptr, level, prio, api_ptr, name_str) \
	static struct device_state __devstate_dts_ord_##ord __attribute__((section(".z_devstate"))); \
	const struct device DEVICE_DT_NAME_GET(ord) \
		__attribute__((section(".z_device_" #level "_P_" #prio "_"), used)) = { \
		.name = name_str, \
		.config = cfg_ptr, \
		.api = api_ptr, \
		.state = &__devstate_dts_ord_##ord, \
		.data = data_ptr, \
	}; \
	static const struct init_entry __init___device_dts_ord_##ord \
		__attribute__((section(".z_init_" #level "_P_" #prio "_SUB_0_"), used)) = { \
		.init_fn = {.dev = init_fn_}, \
		.dev = &DEVICE_DT_NAME_GET(ord), \
	}

#define DEVICE_API(_class, _name) \
	const struct _class##_driver_api _name \
		__attribute__((section("._" #_class "_driver_api.static." #_name), used))

#define DEVICE_API_GET(_class, _dev) ((const struct _class##_driver_api *)(_dev)->api)

const struct device *z_impl_device_get_binding(const char *name);

static inline const struct device *device_get_binding(const char *name)
{
	return z_impl_device_get_binding(name);
}

bool z_impl_device_is_ready(const struct device *dev);

static inline bool device_is_ready(const struct device *dev)
{
	return z_impl_device_is_ready(dev);
}

#endif
