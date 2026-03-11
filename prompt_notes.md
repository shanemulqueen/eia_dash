this file is for storing prompts so we can recreate app building


this app has been lightly test and seems to perform correctly on the following:
- displaying installed capacity on a given time (monthly frequency)
-displaying cached produciton values

we need to

-include date picker GUI element, and make sure it works. Should not be reset when other filter/ GUI elements are changed

I am currenlty getting the following error when i run the streamlit page (though it still loads and works for existing funcitonality): 
Invalid argument `type` passed into Input with ID "end-date".
Expected one of ["text","number","password","email","range","search","tel","url","hidden"].
Value provided: "month"
Maybe the date picker needs to be a part of a separate call back that filters the loaded dataaframe? The slider UI element on the production groph should remain

There should be two date range pickers- one for eaach of the graphs. 


On the first installed capacity graph, we need to add a toggle GUI element to switch between:
     cumulative installed capacity (current display, COD <= period) 
     capacity going online that month ()

-write a markdown file with instructions for setup and use of the tool

end prompt file 