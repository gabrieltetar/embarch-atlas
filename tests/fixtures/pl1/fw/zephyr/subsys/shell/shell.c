#include <zephyr/kernel.h>
#include <zephyr/device.h>
#include <zephyr/shell.h>

static struct k_thread shell_thread_data;
K_THREAD_STACK_DEFINE(shell_uart_stack, 1536);
static volatile int shell_last;

static void shell_thread(void *p1, void *p2, void *p3)
{
	for (;;) {
		shell_last++;
		k_sleep(K_FOREVER);
	}
}

int shell_print_value(const struct shell *sh, int value)
{
	shell_last = value;
	return 0;
}

static int shell_uart_init(void)
{
	(void)k_thread_create(&shell_thread_data, shell_uart_stack, sizeof(shell_uart_stack), shell_thread, NULL,
			      NULL, NULL, 14, 0, K_NO_WAIT);
	return 0;
}

SYS_INIT(shell_uart_init, POST_KERNEL, 50);
