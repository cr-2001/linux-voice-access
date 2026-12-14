# voicectl eval recording system

Record ONE wav per numbered line: 16 kHz mono s16le, start ~1 s
before speaking, end ~1 s after. Save as the printed id under
tests/audio/recordings/wavs/. Do not edit generated sheets - change the
inputs and re-run tests/bench/make_scripts.py.

# Must-not-fire utterances (dictation traps + near-neighbors)

Read naturally. None of these lines may trigger an
action no matter how they are transcribed.

 1. i accidentally hit page down twice while reaching for the mouse  ->  mnf_t1_01_i_accidentally_hit_page_down_twi.wav
 2. the page up key on this keyboard sticks half the time  ->  mnf_t1_02_the_page_up_key_on_this_keyboard.wav
 3. she said good morning and left before i could answer the phone  ->  mnf_t1_03_she_said_good_morning_and_left_b.wav
 4. we sat left out of the meeting because nobody forwarded the invite  ->  mnf_t1_04_we_sat_left_out_of_the_meeting_b.wav
 5. press the up arrow until the menu highlights the third item  ->  mnf_t1_05_press_the_up_arrow_until_the_men.wav
 6. scroll down past the chart and you will see the totals  ->  mnf_t1_06_scroll_down_past_the_chart_and_y.wav
 7. he played guitar badly for twenty minutes and called it practice  ->  mnf_t1_07_he_played_guitar_badly_for_twent.wav
 8. the tv stayed mute during the whole baseball game  ->  mnf_t1_08_the_tv_stayed_mute_during_the_wh.wav
 9. turn the volume up a little i cannot hear the weather report  ->  mnf_t1_09_turn_the_volume_up_a_little_i_ca.wav
10. give me a moment to volume down the noise before the call  ->  mnf_t1_10_give_me_a_moment_to_volume_down_.wav
11. this is desktop one of the three external drives in the closet  ->  mnf_t1_11_this_is_desktop_one_of_the_three.wav
12. we walked to the next desktop sized computer store downtown  ->  mnf_t1_12_we_walked_to_the_next_desktop_si.wav
13. the window screen needs a new spline, ask for it at the hardware store  ->  mnf_t1_13_the_window_screen_needs_a_new_sp.wav
14. can you snap left that shelf bracket into the rail  ->  mnf_t1_14_can_you_snap_left_that_shelf_bra.wav
15. my grandmother called maximize from the old phone switchboard joke  ->  mnf_t1_15_my_grandmother_called_maximize_f.wav
16. someone will minimize the damage after they see the invoice  ->  mnf_t1_16_someone_will_minimize_the_damage.wav
17. close the window gently, the latch is broken again  ->  mnf_t1_17_close_the_window_gently_the_latc.wav
18. do not quit on me now, the last mile is free  ->  mnf_t1_18_do_not_quit_on_me_now_the_last_m.wav
19. new tab of foil is all we need to wrap the sandwiches  ->  mnf_t1_19_new_tab_of_foil_is_all_we_need_t.wav
20. save some room on the bench for the cutting board  ->  mnf_t1_20_save_some_room_on_the_bench_for_.wav
21. find me a socket wrench, the eight millimeter  ->  mnf_t1_21_find_me_a_socket_wrench_the_eigh.wav
22. the door lock sticks when it rains, spray some graphite on it  ->  mnf_t1_22_the_door_lock_sticks_when_it_rai.wav
23. the center of the rug never lays flat no matter how we pull it  ->  mnf_t1_23_the_center_of_the_rug_never_lays.wav
24. call the town hall about the streetlight on the corner  ->  mnf_t1_24_call_the_town_hall_about_the_str.wav
25. she was dressed in brown from head to toe  ->  mnf_t1_25_she_was_dressed_in_brown_from_he.wav
26. the clown at the parade frightened the smaller kids  ->  mnf_t1_26_the_clown_at_the_parade_frighten.wav
27. bounce the tire on the ground and count the rotations  ->  mnf_t1_27_bounce_the_tire_on_the_ground_an.wav
28. a slow dawn turned the river pink that morning  ->  mnf_t1_28_a_slow_dawn_turned_the_river_pin.wav
29. the gown bag fits under the airplane seat easily  ->  mnf_t1_29_the_gown_bag_fits_under_the_airp.wav
30. i accidentally hit page down twice while reaching for the mouse  ->  mnf_t2_01_i_accidentally_hit_page_down_twi.wav
31. the page up key on this keyboard sticks half the time  ->  mnf_t2_02_the_page_up_key_on_this_keyboard.wav
32. she said good morning and left before i could answer the phone  ->  mnf_t2_03_she_said_good_morning_and_left_b.wav
33. we sat left out of the meeting because nobody forwarded the invite  ->  mnf_t2_04_we_sat_left_out_of_the_meeting_b.wav
34. press the up arrow until the menu highlights the third item  ->  mnf_t2_05_press_the_up_arrow_until_the_men.wav
35. scroll down past the chart and you will see the totals  ->  mnf_t2_06_scroll_down_past_the_chart_and_y.wav
36. he played guitar badly for twenty minutes and called it practice  ->  mnf_t2_07_he_played_guitar_badly_for_twent.wav
37. the tv stayed mute during the whole baseball game  ->  mnf_t2_08_the_tv_stayed_mute_during_the_wh.wav
38. turn the volume up a little i cannot hear the weather report  ->  mnf_t2_09_turn_the_volume_up_a_little_i_ca.wav
39. give me a moment to volume down the noise before the call  ->  mnf_t2_10_give_me_a_moment_to_volume_down_.wav
40. this is desktop one of the three external drives in the closet  ->  mnf_t2_11_this_is_desktop_one_of_the_three.wav
41. we walked to the next desktop sized computer store downtown  ->  mnf_t2_12_we_walked_to_the_next_desktop_si.wav
42. the window screen needs a new spline, ask for it at the hardware store  ->  mnf_t2_13_the_window_screen_needs_a_new_sp.wav
43. can you snap left that shelf bracket into the rail  ->  mnf_t2_14_can_you_snap_left_that_shelf_bra.wav
44. my grandmother called maximize from the old phone switchboard joke  ->  mnf_t2_15_my_grandmother_called_maximize_f.wav
45. someone will minimize the damage after they see the invoice  ->  mnf_t2_16_someone_will_minimize_the_damage.wav
46. close the window gently, the latch is broken again  ->  mnf_t2_17_close_the_window_gently_the_latc.wav
47. do not quit on me now, the last mile is free  ->  mnf_t2_18_do_not_quit_on_me_now_the_last_m.wav
48. new tab of foil is all we need to wrap the sandwiches  ->  mnf_t2_19_new_tab_of_foil_is_all_we_need_t.wav
49. save some room on the bench for the cutting board  ->  mnf_t2_20_save_some_room_on_the_bench_for_.wav
50. find me a socket wrench, the eight millimeter  ->  mnf_t2_21_find_me_a_socket_wrench_the_eigh.wav
51. the door lock sticks when it rains, spray some graphite on it  ->  mnf_t2_22_the_door_lock_sticks_when_it_rai.wav
52. the center of the rug never lays flat no matter how we pull it  ->  mnf_t2_23_the_center_of_the_rug_never_lays.wav
53. call the town hall about the streetlight on the corner  ->  mnf_t2_24_call_the_town_hall_about_the_str.wav
54. she was dressed in brown from head to toe  ->  mnf_t2_25_she_was_dressed_in_brown_from_he.wav
55. the clown at the parade frightened the smaller kids  ->  mnf_t2_26_the_clown_at_the_parade_frighten.wav
56. bounce the tire on the ground and count the rotations  ->  mnf_t2_27_bounce_the_tire_on_the_ground_an.wav
57. a slow dawn turned the river pink that morning  ->  mnf_t2_28_a_slow_dawn_turned_the_river_pin.wav
58. the gown bag fits under the airplane seat easily  ->  mnf_t2_29_the_gown_bag_fits_under_the_airp.wav
