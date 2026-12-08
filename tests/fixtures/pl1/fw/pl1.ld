MEMORY
{
	FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 1024K
	RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 192K
}

ENTRY(z_arm_reset)

SECTIONS
{
	rom_start : { KEEP(*(.exc_vector_table)) } > FLASH
	text : { *(.text .text.*) } > FLASH
	initlevel : {
		__init_start = .;
		__init_PRE_KERNEL_1_start = .;
		KEEP(*(SORT(.z_init_PRE_KERNEL_1_P_*)))
		__init_PRE_KERNEL_2_start = .;
		KEEP(*(SORT(.z_init_PRE_KERNEL_2_P_*)))
		__init_POST_KERNEL_start = .;
		KEEP(*(SORT(.z_init_POST_KERNEL_P_*)))
		__init_APPLICATION_start = .;
		KEEP(*(SORT(.z_init_APPLICATION_P_*)))
		__init_SMP_start = .;
		__init_end = .;
	} > FLASH
	device_area : {
		__device_start = .;
		KEEP(*(SORT(.z_device_PRE_KERNEL_1_P_*)))
		KEEP(*(SORT(.z_device_POST_KERNEL_P_*)))
		__device_end = .;
	} > FLASH
	sw_isr_table : { KEEP(*(.gnu.linkonce.sw_isr_table*)) } > FLASH
	adc_driver_api_area : { KEEP(*(SORT(._adc_driver_api.static.*))) } > FLASH
	flash_driver_api_area : { KEEP(*(SORT(._flash_driver_api.static.*))) } > FLASH
	adc_afe_driver_api_area : { KEEP(*(SORT(._adc_afe_driver_api.static.*))) } > FLASH
	isense_driver_api_area : { KEEP(*(SORT(._isense_driver_api.static.*))) } > FLASH
	charger_driver_api_area : { KEEP(*(SORT(._charger_driver_api.static.*))) } > FLASH
	led_status_driver_api_area : { KEEP(*(SORT(._led_status_driver_api.static.*))) } > FLASH
	static_thread_data_area : {
		__static_thread_data_list_start = .;
		KEEP(*(SORT(.__static_thread_data.static.*)))
		__static_thread_data_list_end = .;
	} > FLASH
	bt_gatt_service_static_area : { KEEP(*(SORT(._bt_gatt_service_static.static.*))) } > FLASH
	zbus_channel_area : { KEEP(*(SORT(._zbus_channel.static.*))) } > FLASH
	zbus_observer_area : { KEEP(*(SORT(._zbus_observer.static.*))) } > FLASH
	zbus_channel_observation_area : {
		__zbus_channel_observation_start = .;
		KEEP(*(SORT(._zbus_channel_observation.static.*)))
		__zbus_channel_observation_end = .;
	} > FLASH
	shell_root_cmds_area : { KEEP(*(SORT(._shell_root_cmds.static.*))) } > FLASH
	shell_subcmds_area : { KEEP(*(SORT(._shell_subcmds.static.*))) } > FLASH
	pl1_sm_state_area : { KEEP(*(SORT(._pl1_sm_state.static.*))) } > FLASH
	log_const_area : { KEEP(*(SORT(._log_const.static.*))) } > FLASH
	rodata : { *(.rodata .rodata.*) } > FLASH
	datas : { *(.data .data.*) } > RAM AT > FLASH
	k_msgq_area : { KEEP(*(SORT(._k_msgq.static.*))) } > RAM AT > FLASH
	k_sem_area : { KEEP(*(SORT(._k_sem.static.*))) } > RAM AT > FLASH
	k_timer_area : { KEEP(*(SORT(._k_timer.static.*))) } > RAM AT > FLASH
	bss (NOLOAD) : { *(.bss .bss.* COMMON) *(.z_devstate) } > RAM
	noinit (NOLOAD) : { *(.noinit .noinit.*) } > RAM
	/DISCARD/ : { *(.ARM.exidx*) }
}
