#include <zephyr/kernel.h>
#include <zephyr/device.h>

extern const struct init_entry __init_start[];
extern const struct init_entry __init_PRE_KERNEL_1_start[];
extern const struct init_entry __init_POST_KERNEL_start[];
extern const struct init_entry __init_APPLICATION_start[];
extern const struct init_entry __init_end[];
extern int main(void);

struct k_thread z_main_thread;
struct k_thread z_idle_threads[1];
K_THREAD_STACK_DEFINE(z_main_stack, 2048);
K_THREAD_STACK_DEFINE(z_idle_stacks, 320);

static void z_sys_init_run_level(const struct init_entry *start, const struct init_entry *end)
{
	for (const struct init_entry *entry = start; entry < end; entry++) {
		if (entry->dev != NULL) {
			entry->init_fn.dev(entry->dev);
		} else {
			entry->init_fn.sys();
		}
	}
}

static void bg_thread_main(void *unused1, void *unused2, void *unused3)
{
	z_sys_init_run_level(__init_POST_KERNEL_start, __init_APPLICATION_start);
	z_sys_init_run_level(__init_APPLICATION_start, __init_end);
	(void)main();
}

void idle(void *unused1, void *unused2, void *unused3)
{
	for (;;) {
		z_impl_k_sleep(K_FOREVER);
	}
}

__attribute__((noinline)) static void init_idle_thread(void)
{
	z_setup_new_thread(&z_idle_threads[0], z_idle_stacks, sizeof(z_idle_stacks), idle, NULL, NULL, NULL, 15, 1,
			   "idle");
}

__attribute__((noinline)) static void prepare_multithreading(void)
{
	z_setup_new_thread(&z_main_thread, z_main_stack, sizeof(z_main_stack), bg_thread_main, NULL, NULL, NULL, 0,
			   1, "main");
	init_idle_thread();
}

void z_cstart(void)
{
	z_sys_init_run_level(__init_PRE_KERNEL_1_start, __init_POST_KERNEL_start);
	prepare_multithreading();
}
