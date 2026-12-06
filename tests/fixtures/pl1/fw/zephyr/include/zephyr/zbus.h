#ifndef ZEPHYR_ZBUS_H_
#define ZEPHYR_ZBUS_H_

#include <zephyr/kernel.h>

struct zbus_channel;

struct zbus_channel_data {
	int16_t observers_start_idx;
	int16_t observers_end_idx;
	struct k_sem sem;
};

struct zbus_channel {
	void *const message;
	const size_t message_size;
	void *const user_data;
	bool (*const validator)(const void *msg, size_t msg_size);
	struct zbus_channel_data *const data;
};

enum zbus_observer_type {
	ZBUS_OBSERVER_LISTENER_TYPE,
	ZBUS_OBSERVER_SUBSCRIBER_TYPE,
};

struct zbus_observer_data {
	bool enabled;
};

struct zbus_observer {
	enum zbus_observer_type type;
	struct zbus_observer_data *const data;
	union {
		struct k_msgq *const queue;
		void (*const callback)(const struct zbus_channel *chan);
	};
};

struct zbus_channel_observation {
	const struct zbus_channel *const chan;
	const struct zbus_observer *const obs;
};

#define ZBUS_CHAN_DEFINE(_name, _type, _validator, _user_data, _init_val) \
	static _type _zbus_message_##_name = _init_val; \
	static struct zbus_channel_data _zbus_chan_data_##_name; \
	const STRUCT_SECTION_ITERABLE(zbus_channel, _name) = { \
		.message = &_zbus_message_##_name, \
		.message_size = sizeof(_type), \
		.user_data = _user_data, \
		.validator = _validator, \
		.data = &_zbus_chan_data_##_name, \
	}

#define ZBUS_LISTENER_DEFINE(_name, _cb) \
	static struct zbus_observer_data _zbus_obs_data_##_name = {.enabled = true}; \
	const STRUCT_SECTION_ITERABLE(zbus_observer, _name) = { \
		.type = ZBUS_OBSERVER_LISTENER_TYPE, \
		.data = &_zbus_obs_data_##_name, \
		.callback = (_cb), \
	}

#define ZBUS_CHAN_ADD_OBS(_chan, _obs) \
	const STRUCT_SECTION_ITERABLE(zbus_channel_observation, _chan##_##_obs##_observation) = { \
		.chan = &_chan, \
		.obs = &_obs, \
	}

int zbus_chan_pub(const struct zbus_channel *chan, const void *msg, k_timeout_t timeout);
int zbus_chan_read(const struct zbus_channel *chan, void *msg, k_timeout_t timeout);

#endif
