#include <zephyr/kernel.h>
#include <zephyr/device.h>

extern const struct _static_thread_data __static_thread_data_list_start[];
extern const struct _static_thread_data __static_thread_data_list_end[];
extern const struct device __device_start[];
extern const struct device __device_end[];

void z_setup_new_thread(struct k_thread *new_thread, k_thread_stack_t *stack, size_t stack_size,
			k_thread_entry_t entry, void *p1, void *p2, void *p3, int prio, uint32_t options,
			const char *name)
{
	new_thread->prio = prio;
	new_thread->stack = stack;
	new_thread->state = options;
	new_thread->regs[0] = (uint32_t)entry;
	new_thread->regs[1] = (uint32_t)stack_size;
	new_thread->regs[2] = (uint32_t)name;
}

k_tid_t z_impl_k_thread_create(struct k_thread *new_thread, k_thread_stack_t *stack, size_t stack_size,
			       k_thread_entry_t entry, void *p1, void *p2, void *p3, int prio, uint32_t options,
			       k_timeout_t delay)
{
	z_setup_new_thread(new_thread, stack, stack_size, entry, p1, p2, p3, prio, options, NULL);
	return new_thread;
}

void z_init_static_threads(void)
{
	for (const struct _static_thread_data *t = __static_thread_data_list_start; t < __static_thread_data_list_end;
	     t++) {
		z_setup_new_thread(t->init_thread, t->init_stack, t->init_stack_size, t->init_entry, t->init_p1,
				   t->init_p2, t->init_p3, t->init_prio, t->init_options, t->init_name);
	}
}

int32_t z_impl_k_sleep(k_timeout_t timeout)
{
	return (int32_t)timeout.ticks;
}

const struct device *z_impl_device_get_binding(const char *name)
{
	for (const struct device *dev = __device_start; dev < __device_end; dev++) {
		const char *a = dev->name;
		const char *b = name;

		while (*a != '\0' && *a == *b) {
			a++;
			b++;
		}
		if (*a == *b) {
			return dev;
		}
	}
	return NULL;
}

bool z_impl_device_is_ready(const struct device *dev)
{
	return dev->state->initialized;
}
